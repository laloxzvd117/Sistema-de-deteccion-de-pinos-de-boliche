"""
Exporta boliche.pt a boliche.onnx para inferencia sin PyTorch.

Correr UNA VEZ en la máquina de desarrollo (donde sí tienes ultralytics):

    python export_onnx.py

Genera models/boliche.onnx listo para usar con onnxruntime.
"""

from pathlib import Path
from ultralytics import YOLO

MODEL_DIR = Path(__file__).resolve().parent / "models"
PT_PATH = MODEL_DIR / "boliche.pt"
ONNX_PATH = MODEL_DIR / "boliche.onnx"
INFER_SIZE = 480


def main():
    if not PT_PATH.exists():
        print(f"❌ No se encontró {PT_PATH}")
        return

    print(f"📦 Cargando {PT_PATH} ...")
    model = YOLO(str(PT_PATH))

    print(f"🔄 Exportando a ONNX (imgsz={INFER_SIZE}) ...")
    result = model.export(format="onnx", imgsz=INFER_SIZE, simplify=True)

    print(f"✅ Modelo exportado: {result}")
    print(f"   Tamaño: {ONNX_PATH.stat().st_size / 1024 / 1024:.1f} MB")
    print()
    print("Ahora puedes usar boliche.onnx con onnxruntime.")
    print("Ya no necesitas ultralytics ni torch en producción.")


if __name__ == "__main__":
    main()
