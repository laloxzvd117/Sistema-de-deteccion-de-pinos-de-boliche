# CAMBIOS: bounding boxes YOLO dinámicos + detección de bola por movimiento (cam0 única)
"""
Detector de objetos para el sistema de boliche.

Usa YOLOv8 nano (Ultralytics) para detectar pinos y bola.
Si no hay un modelo entrenado disponible, usa placeholders
con OpenCV para que el sistema funcione desde el día 1.

Detección de bola sin cam1:
    Cuando no hay cámara del carril, detecta movimiento en cam0
    comparando el frame actual con el de referencia (fondo).
    Esto permite disparar la máquina de estados automáticamente
    aun con una sola cámara.
"""

from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

try:
    from ultralytics import YOLO
    YOLO_AVAILABLE: bool = True
except ImportError:
    YOLO_AVAILABLE = False
    print("⚠️  Ultralytics no disponible. Usando detector placeholder.")


# ══════════════════════════════════════════════════════════════
# ZONA DE CALIBRACIÓN — ROI de los 10 pinos (vista frontal)
# ══════════════════════════════════════════════════════════════
#
# Frame de referencia: 640 x 480 píxeles
# Cámara a 1-2 metros de frente a los pinos, imagen rotada a landscape.
#
# Vista frontal:
#     Fondo (arriba, pequeños):  [7] [8] [9] [10]
#     Fila 3:                       [4] [5] [6]
#     Fila 2:                          [2] [3]
#     Frente (abajo, grande):             [1]
#
# ⚠️  Ajustar con update_roi() tras ver el overlay sobre los pinos reales.
#
_PIN_ROIS: Dict[int, Tuple[int, int, int, int]] = {
    1:  (300, 350, 60, 70),
    2:  (230, 270, 50, 60),
    3:  (370, 270, 50, 60),
    4:  (160, 195, 45, 55),
    5:  (300, 195, 45, 55),
    6:  (440, 195, 45, 55),
    7:  (120, 130, 40, 50),
    8:  (220, 130, 40, 50),
    9:  (330, 130, 40, 50),
    10: (440, 130, 40, 50),
}

_PLACEHOLDER_VARIANCE_THRESHOLD: float = 150.0
_PLACEHOLDER_BRIGHTNESS_THRESHOLD: float = 60.0

# ══════════════════════════════════════════════════════════════
# PREPROCESADO ADAPTATIVO (contraste local para YOLO)
# ══════════════════════════════════════════════════════════════
# En el carril del Centro Deportivo Veracruzano los pinos blancos
# se funden con el fondo claro (madera + luces de la máquina).
# Un CLAHE suave sobre el canal L (Lab) separa cada pino del fondo
# sin alterar los colores de las marcas rojas.
#
# Medido sobre fotos reales (1600x1200 del carril):
#   - contraste local medio sin preproc.: 7.4 (plano)
#   - con CLAHE clip=2.5, tile=8x8:       13.8 (casi 2x)
#
# El preproc. se aplica SIEMPRE porque el carril es consistentemente
# plano; no empeora imágenes bien contrastadas (clipLimit bajo).
_CLAHE_CLIP_LIMIT: float = 2.5
_CLAHE_TILE_GRID: Tuple[int, int] = (8, 8)
# Si quieres desactivarlo temporalmente para A/B testing:
_PREPROCESS_ENABLED: bool = True

# Umbral de movimiento para detectar la bola desde cam0 (píxeles cambiados / total)
_MOTION_THRESHOLD: float = 0.03   # 3 % del área inferior del frame
_MOTION_MIN_AREA: int = 1200       # área mínima del contorno de movimiento (px²)
_MOTION_GLOBAL_MAX: float = 0.35   # si cambia más de esto del área, es cámara/luz, no bola

# ══════════════════════════════════════════════════════════════
# CLASIFICACIÓN DE PIE / CAÍDO  (ajustar si hace falta)
# ══════════════════════════════════════════════════════════════
# Un pino de pie es más alto que ancho. Uno caído queda acostado
# o escorzado, y su caja se vuelve cuadrada o más ancha que alta.
#
#   alto / ancho >= _STANDING_ASPECT  → DE PIE   (verde)
#   alto / ancho <  _STANDING_ASPECT  → CAÍDO    (rojo)
#
# Con la cámara a 1.5-2 m y los pinos de frente, 1.5 funciona bien.
# Si marca caídos los que están de pie, baja el valor (p. ej. 1.3).
# Si marca de pie los caídos, súbelo (p. ej. 1.8).
_STANDING_ASPECT: float = 1.5

# Altura mínima de la caja en píxeles para considerarla un pino real
_MIN_PIN_HEIGHT: int = 18


class BowlingDetector:
    """Detector de pinos y bola para el sistema de boliche."""

    def __init__(
        self,
        model_path: Optional[str] = None,
        pin_threshold: float = 0.35,
        ball_threshold: float = 0.5,
    ) -> None:
        self.pin_threshold: float = pin_threshold
        self.ball_threshold: float = ball_threshold
        self.infer_size: int = 480
        self.model: Optional["YOLO"] = None
        self.use_yolo: bool = False
        self.pin_rois: Dict[int, Tuple[int, int, int, int]] = dict(_PIN_ROIS)
        self.reference_frame: Optional[np.ndarray] = None

        # Frame previo para detección de movimiento (bola desde cam0)
        self._prev_gray: Optional[np.ndarray] = None

        # CLAHE para realzar el contraste local y que YOLO distinga
        # los pinos del fondo claro del carril (pre-creado por rendimiento).
        self._clahe = cv2.createCLAHE(
            clipLimit=_CLAHE_CLIP_LIMIT,
            tileGridSize=_CLAHE_TILE_GRID,
        )

        if YOLO_AVAILABLE and model_path:
            model_file = Path(model_path)
            if model_file.exists():
                try:
                    self.model = YOLO(str(model_file))
                    self.use_yolo = True
                    print(f"✅ Modelo YOLO cargado: {model_file}")
                except Exception as e:
                    print(f"⚠️  Error cargando modelo YOLO: {e}")
            else:
                print(f"⚠️  Modelo no encontrado en {model_file}. Usando placeholder.")
        elif YOLO_AVAILABLE:
            try:
                self.model = YOLO("yolov8n.pt")
                self.use_yolo = True
                print("✅ YOLOv8n COCO cargado (sin clases de boliche)")
            except Exception as e:
                print(f"⚠️  Error cargando YOLOv8n: {e}")

        if not self.use_yolo:
            print("🔧 Modo placeholder activado.")

    # ──────────────────────────────────────────────────────────
    # Calibración
    # ──────────────────────────────────────────────────────────

    def update_roi(self, pin_id: int, x: int, y: int, w: int, h: int) -> None:
        """Actualiza la ROI de un pino en tiempo de ejecución."""
        if not 1 <= pin_id <= 10:
            raise ValueError(f"pin_id debe estar entre 1 y 10. Recibido: {pin_id}")
        if w <= 0 or h <= 0:
            raise ValueError("Ancho y alto deben ser positivos.")
        self.pin_rois[pin_id] = (x, y, w, h)
        print(f"🔧 ROI actualizada — pino {pin_id}: ({x}, {y}, {w}, {h})")

    def set_reference_frame(self, frame: np.ndarray) -> None:
        """Guarda el frame de fondo sin pinos para comparación."""
        self.reference_frame = frame.copy()
        print("📸 Frame de referencia guardado.")

    def get_roi(self, pin_id: int) -> Tuple[int, int, int, int]:
        """Retorna la ROI actual de un pino."""
        return self.pin_rois[pin_id]

    def get_all_rois(self) -> Dict[int, Tuple[int, int, int, int]]:
        """Retorna todas las ROI actuales."""
        return dict(self.pin_rois)

    # ──────────────────────────────────────────────────────────
    # Detección de pinos
    # ──────────────────────────────────────────────────────────

    def detect_pins(self, frame: np.ndarray) -> List[bool]:
        """Detecta qué pinos están de pie en el frame."""
        if frame is None or frame.size == 0:
            return [False] * 10
        if self.use_yolo and self._has_bowling_classes():
            return self.pins_from_boxes(self.run_yolo(frame))
        return self._detect_pins_placeholder(frame)

    def _preprocess_for_yolo(self, frame: np.ndarray) -> np.ndarray:
        """
        Realza el contraste local del frame antes de pasarlo a YOLO.

        Aplica CLAHE sobre el canal L (luminancia) del espacio Lab:
        separa los pinos del fondo claro sin alterar los colores de
        las marcas rojas. Barato en CPU (~1-2 ms a 640x480).
        """
        if not _PREPROCESS_ENABLED or frame is None or frame.size == 0:
            return frame
        try:
            lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
            l, a, b = cv2.split(lab)
            l = self._clahe.apply(l)
            return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)
        except cv2.error:
            # Si el frame ya es gris u otra condición rara, fallback silencioso.
            return frame

    def run_yolo(self, frame: np.ndarray) -> List[Tuple[int, int, int, int, str, float]]:
        """Corre YOLO una sola vez y devuelve (x1, y1, x2, y2, clase, conf)."""
        if not self.use_yolo or self.model is None:
            return []
        # Realzar contraste local antes de inferir: ayuda mucho con pinos
        # blancos sobre fondo claro del carril del CDV.
        frame_enh = self._preprocess_for_yolo(frame)
        results = self.model(
            frame_enh, imgsz=self.infer_size, conf=0.25, verbose=False
        )[0]
        boxes: List[Tuple[int, int, int, int, str, float]] = []
        for box in results.boxes:
            x1, y1, x2, y2 = map(int, box.xyxy[0].tolist())
            name = self.model.names[int(box.cls[0])]
            boxes.append((x1, y1, x2, y2, name, float(box.conf[0])))
        return boxes

    def classify_boxes(self, boxes):
        """
        Separa las cajas en pinos de pie y pinos caídos.

        Devuelve (de_pie, caidos); cada elemento es
        (x1, y1, x2, y2, conf, de_pie).
        """
        candidatos = []
        for x1, y1, x2, y2, name, conf in boxes:
            if name == "knocked":
                candidatos.append((x1, y1, x2, y2, conf, False))
                continue
            if name != "pin" or conf < self.pin_threshold:
                continue

            ancho = max(1, x2 - x1)
            alto = max(1, y2 - y1)
            if alto < _MIN_PIN_HEIGHT:
                continue

            de_pie = (alto / ancho) >= _STANDING_ASPECT
            candidatos.append((x1, y1, x2, y2, conf, de_pie))

        candidatos.sort(key=lambda c: c[4], reverse=True)
        candidatos = candidatos[:10]

        de_pie = [c for c in candidatos if c[5]]
        caidos = [c for c in candidatos if not c[5]]
        return de_pie, caidos

    def pins_from_boxes(self, boxes) -> List[bool]:
        """Lista de 10 bool: cuántos pinos están de pie según las cajas."""
        de_pie, _ = self.classify_boxes(boxes)
        n = min(len(de_pie), 10)
        return [True] * n + [False] * (10 - n)

    def _detect_pins_placeholder(self, frame: np.ndarray) -> List[bool]:
        """Detección por análisis de ROI (varianza + brillo)."""
        h, w = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        pins_standing: List[bool] = []

        for pin_id in range(1, 11):
            rx, ry, rw, rh = self.pin_rois[pin_id]
            x1 = max(0, rx)
            y1 = max(0, ry)
            x2 = min(w, rx + rw)
            y2 = min(h, ry + rh)
            roi = gray[y1:y2, x1:x2]

            if roi.size == 0:
                pins_standing.append(False)
                continue

            variance = float(np.var(roi))
            mean_brightness = float(np.mean(roi))
            is_standing = (
                variance > _PLACEHOLDER_VARIANCE_THRESHOLD
                or mean_brightness > _PLACEHOLDER_BRIGHTNESS_THRESHOLD
            )
            pins_standing.append(is_standing)

        return pins_standing

    # ──────────────────────────────────────────────────────────
    # Detección de bola
    # ──────────────────────────────────────────────────────────

    def detect_ball(self, frame: np.ndarray) -> bool:
        """
        Detecta si la bola está presente por movimiento en el frame.

        Analiza diferencia entre frames consecutivos en la mitad inferior.
        """
        if frame is None or frame.size == 0:
            return False
        return self._detect_ball_motion(frame)

    def _detect_ball_motion(self, frame: np.ndarray) -> bool:
        """
        Detecta la bola por diferencia de movimiento respecto al frame anterior.

        Analiza solo la mitad inferior del frame (donde entra la bola
        antes de golpear los pinos en vista frontal o lateral).

        Returns:
            True si se detecta movimiento significativo (bola en movimiento).
        """
        h, w = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (7, 7), 0)

        # Solo analizar la mitad inferior del frame
        roi_gray = gray[h // 2:, :]

        if self._prev_gray is None:
            self._prev_gray = roi_gray.copy()
            return False

        # Diferencia absoluta entre frames consecutivos
        diff = cv2.absdiff(self._prev_gray, roi_gray)
        self._prev_gray = roi_gray.copy()

        # Umbralizar para obtener píxeles de movimiento
        _, thresh = cv2.threshold(diff, 25, 255, cv2.THRESH_BINARY)

        if cv2.countNonZero(thresh) / thresh.size > _MOTION_GLOBAL_MAX:
            return False

        thresh = cv2.dilate(thresh, None, iterations=2)

        contours, _ = cv2.findContours(
            thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )

        for cnt in contours:
            if cv2.contourArea(cnt) >= _MOTION_MIN_AREA:
                return True

        return False

    def _detect_ball_placeholder(self, frame: np.ndarray) -> bool:
        """
        Placeholder legacy: detecta bola por HoughCircles.
        Mantenido por compatibilidad; _detect_ball_motion() es preferido.
        """
        h, w = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        roi = gray[h // 2:, :]
        blurred = cv2.GaussianBlur(roi, (9, 9), 2)
        circles = cv2.HoughCircles(
            blurred,
            cv2.HOUGH_GRADIENT,
            dp=1.2,
            minDist=50,
            param1=80,
            param2=30,
            minRadius=10,
            maxRadius=60,
        )
        return circles is not None

    # ──────────────────────────────────────────────────────────
    # Overlay de debug
    # ──────────────────────────────────────────────────────────

    def draw_debug_overlay(
        self,
        frame: np.ndarray,
        pins: List[bool],
        ball_detected: bool,
        boxes=None,
    ) -> np.ndarray:
        """
        Dibuja información de debug sobre el frame.

        - Con YOLO activo: bounding boxes dinámicos con clase y confianza
          + ROIs estáticas de referencia (grosor 1).
        - Sin YOLO: ROIs estáticas verde/rojo con número de pino (grosor 2).
        """
        output = frame.copy()

        if self.use_yolo:
            # ── Bounding boxes dinámicos de YOLO ──────────────
            if boxes is None:
                boxes = self.run_yolo(frame)

            de_pie, caidos = self.classify_boxes(boxes)

            for x1, y1, x2, y2, conf, _ in de_pie:
                cv2.rectangle(output, (x1, y1), (x2, y2), (0, 255, 0), 2)
                cv2.putText(
                    output, f"PIE {conf * 100:.0f}%",
                    (x1, y1 - 8),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                    (0, 255, 0), 2, cv2.LINE_AA,
                )

            for x1, y1, x2, y2, conf, _ in caidos:
                cv2.rectangle(output, (x1, y1), (x2, y2), (0, 0, 255), 2)
                cv2.putText(
                    output, f"CAIDO {conf * 100:.0f}%",
                    (x1, y1 - 8),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                    (0, 0, 255), 2, cv2.LINE_AA,
                )

            has_bowling = self._has_bowling_classes()
            mode_text = "YOLO" if has_bowling else "YOLO-COCO"

        else:
            # ── Modo placeholder: ROIs estáticas con número ────
            for pin_id in range(1, 11):
                rx, ry, rw, rh = self.pin_rois[pin_id]
                standing = pins[pin_id - 1] if pin_id - 1 < len(pins) else False
                color = (0, 255, 0) if standing else (0, 0, 255)

                cv2.rectangle(output, (rx, ry), (rx + rw, ry + rh), color, 2)
                cv2.putText(
                    output, str(pin_id),
                    (rx + rw // 2 - 8, ry - 6),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                    color, 2, cv2.LINE_AA,
                )

            mode_text = "PLACEHOLDER"

        # ── Indicadores de estado ──────────────────────────────
        # Conteo de pinos de pie
        pinos_de_pie = sum(pins)
        cv2.putText(
            output, f"Pinos en pie: {pinos_de_pie}",
            (10, 90),
            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 0), 2, cv2.LINE_AA,
        )

        # Bola
        ball_text = "BOLA: SI" if ball_detected else "BOLA: NO"
        ball_color = (0, 255, 255) if ball_detected else (128, 128, 128)
        cv2.putText(output, ball_text, (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, ball_color, 2)

        # Modo
        cv2.putText(output, f"Modo: {mode_text}", (10, 60),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 200), 1)

        return output

    # ──────────────────────────────────────────────────────────
    # Utilidades
    # ──────────────────────────────────────────────────────────

    def _has_bowling_classes(self) -> bool:
        """Verifica si el modelo tiene la clase 'pin' (los caídos se calculan por diferencia)."""
        if self.model is None:
            return False
        return "pin" in set(self.model.names.values())

    def _closest_pin_position(self, cx: float, cy: float) -> Optional[int]:
        """Encuentra el pino más cercano a coordenadas normalizadas."""
        min_dist = float("inf")
        closest_idx: Optional[int] = None

        for pin_id in range(1, 11):
            rx, ry, rw, rh = self.pin_rois[pin_id]
            px = (rx + rw / 2) / 640.0
            py = (ry + rh / 2) / 480.0
            dist = ((cx - px) ** 2 + (cy - py) ** 2) ** 0.5
            if dist < min_dist:
                min_dist = dist
                closest_idx = pin_id - 1

        return closest_idx if min_dist <= 0.08 else None
