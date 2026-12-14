"""
Punto de entrada del sistema de monitoreo de boliche.

Levanta el servidor FastAPI, monta archivos estáticos, registra las
plantillas y routers, e inicia el pipeline de visión al arrancar.

La cámara se elige desde la pantalla web /setup. Al arrancar se usa
una cámara simulada (índice -1) para no bloquear el inicio si no hay
cámara conectada; el usuario la cambia en caliente desde el setup.

Uso:
    python main.py
"""

import os

# Silencia los warnings de OpenCV cuando find_usb_cameras() barre
# índices que no existen. Debe ir ANTES del import de cv2.
os.environ["OPENCV_LOG_LEVEL"] = "ERROR"

from contextlib import asynccontextmanager
from pathlib import Path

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

# Cámara por defecto al arrancar: -1 = simulada silenciosa.
# El usuario elige la cámara real (USB o IP) desde /setup.
DEFAULT_CAM_SOURCE: int = -1


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Ciclo de vida de la app: inicia y detiene el pipeline de visión."""
    from vision.camera import CameraStream
    from api.routes import init_vision_system, start_vision_system, stop_vision_system

    onnx_path = MODELS_DIR / "boliche.onnx"
    pt_path = MODELS_DIR / "boliche.pt"

    if onnx_path.exists():
        from vision.detector_onnx import BowlingDetector
        model_path = str(onnx_path)
        print("🔧 Usando detector ONNX (ligero)")
    else:
        from vision.detector import BowlingDetector
        model_path = str(pt_path)
        print("🔧 Usando detector PyTorch (pesado)")

    cam = CameraStream(camera_index=DEFAULT_CAM_SOURCE)
    cam.start()

    det = BowlingDetector(model_path=model_path)

    init_vision_system(cam, det)
    start_vision_system()

    print("=" * 50)
    print("  Sistema de Monitoreo de Boliche iniciado")
    print("=" * 50)
    print(f"  Abre:    http://localhost:8000/setup")
    print(f"  Exports: {EXPORTS_DIR}")
    print(f"  Models:  {MODELS_DIR}")
    print("=" * 50)

    yield

    stop_vision_system()
    print("Servidor detenido")


app: FastAPI = FastAPI(
    title="Sistema de Monitoreo de Boliche",
    description="Scorekeeper automatico con vision por computadora",
    version="1.0.0",
    lifespan=lifespan,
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


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Sistema de Monitoreo de Boliche")
    parser.add_argument("--port", type=int, default=8000, help="Puerto HTTP (default: 8000)")
    parser.add_argument("--lane", type=int, default=1, help="Número de carril (1 o 2)")
    args = parser.parse_args()

    print(f"🎳 Carril {args.lane} en puerto {args.port}")

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=args.port,
        reload=False,
        log_level="info",
    )
