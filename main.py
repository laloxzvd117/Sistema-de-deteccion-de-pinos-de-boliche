"""
Punto de entrada del sistema de monitoreo de boliche.

Levanta el servidor FastAPI, monta archivos estáticos, registra las
plantillas y routers, e inicia el pipeline de visión al arrancar.

Selector de cámara al inicio:
    Muestra un menú en consola para elegir IP Webcam o cámara USB.

Uso:
    python main.py
"""

import sys
from pathlib import Path
from typing import Union

import uvicorn
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from api.routes import router as api_router
from api.websocket import router as ws_router

BASE_DIR: Path = Path(__file__).resolve().parent
STATIC_DIR: Path = BASE_DIR / "static"
TEMPLATES_DIR: Path = BASE_DIR / "templates"
EXPORTS_DIR: Path = BASE_DIR / "exports"
MODELS_DIR: Path = BASE_DIR / "models"

EXPORTS_DIR.mkdir(exist_ok=True)
MODELS_DIR.mkdir(exist_ok=True)

_DEFAULT_IP: str = "http://10.175.114.35:8080/video"

CAM_SOURCE: Union[int, str] = _DEFAULT_IP


def _prompt_cam_source() -> Union[int, str]:
    """Menú en consola para elegir la fuente de la cámara."""
    from vision.camera import find_usb_cameras

    print("\n" + "=" * 50)
    print("   SISTEMA DE BOLICHE — Configuracion de camara")
    print("=" * 50)

    print("\n   [1] IP Webcam (celular via WiFi)")
    print("   [2] Camara USB")
    print(f"   [3] Usar valor predeterminado: {_DEFAULT_IP}")

    while True:
        opcion = input("\n   Elige una opcion [1/2/3]: ").strip()
        if opcion == "1":
            ip = input("   URL de IP Webcam (ej. http://192.168.1.X:8080/video): ").strip()
            result = ip if ip else _DEFAULT_IP
            break
        elif opcion == "2":
            usb_list = find_usb_cameras()
            if usb_list:
                print(f"   Camaras USB detectadas: {usb_list}")
                idx_str = input(f"   Indice a usar [{usb_list[0]}]: ").strip()
                result = int(idx_str) if idx_str.isdigit() else usb_list[0]
            else:
                print("   No se detectaron camaras USB. Usando IP predeterminada.")
                result = _DEFAULT_IP
            break
        elif opcion == "3" or opcion == "":
            result = _DEFAULT_IP
            break
        else:
            print("   Opcion invalida, intenta de nuevo.")

    print(f"\n   Camara -> {result}")
    print("=" * 50 + "\n")
    return result


app: FastAPI = FastAPI(
    title="Sistema de Monitoreo de Boliche",
    description="Scorekeeper automatico con vision por computadora",
    version="1.0.0",
)


@app.middleware("http")
async def no_cache_static(request: Request, call_next):
    """Evita que el navegador cachee style.css y game.js durante el desarrollo."""
    response = await call_next(request)
    if request.url.path.startswith("/static"):
        response.headers["Cache-Control"] = "no-store, must-revalidate"
    return response


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/exports", StaticFiles(directory=str(EXPORTS_DIR)), name="exports")

templates: Jinja2Templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
app.state.templates = templates

app.include_router(api_router)
app.include_router(ws_router)


@app.on_event("startup")
async def startup_event() -> None:
    """Inicia camara, detector y pipeline de vision."""
    from vision.camera import CameraStream
    from vision.detector import BowlingDetector
    from api.routes import init_vision_system, start_vision_system

    cam = CameraStream(camera_index=CAM_SOURCE)
    cam.start()

    model_path = str(MODELS_DIR / "boliche.pt")
    det = BowlingDetector(model_path=model_path)

    init_vision_system(cam, det)
    start_vision_system()

    print("Sistema de Monitoreo de Boliche iniciado")
    print(f"   Camara: {CAM_SOURCE}")
    print(f"   Exports: {EXPORTS_DIR}")
    print(f"   Models:  {MODELS_DIR}")


@app.on_event("shutdown")
async def shutdown_event() -> None:
    """Detiene el pipeline de vision."""
    from api.routes import stop_vision_system
    stop_vision_system()
    print("Servidor detenido")


if __name__ == "__main__":
    _m = sys.modules[__name__]
    _m.CAM_SOURCE = _prompt_cam_source()

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
        reload=False,
        log_level="info",
    )
