"""
Detector de pinos usando ONNX Runtime (sin PyTorch ni Ultralytics).

Reemplaza detector.py para producción/empaquetado. Misma interfaz pública:
    - detect_pins(frame) → List[bool]
    - detect_ball(frame) → bool
    - run_yolo(frame) → List[Tuple]
    - classify_boxes(boxes) → (de_pie, caidos)
    - pins_from_boxes(boxes) → List[bool]
    - draw_debug_overlay(frame, pins, ball, boxes) → frame
"""

from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

try:
    import onnxruntime as ort
    ORT_AVAILABLE = True
except ImportError:
    ORT_AVAILABLE = False
    print("⚠️  onnxruntime no disponible. Usando detector placeholder.")


_CLAHE_CLIP_LIMIT: float = 2.5
_CLAHE_TILE_GRID: Tuple[int, int] = (8, 8)
_PREPROCESS_ENABLED: bool = True

_MOTION_THRESHOLD: float = 0.03
_MOTION_MIN_AREA: int = 1200
_MOTION_GLOBAL_MAX: float = 0.35

_STANDING_ASPECT: float = 1.5
_MIN_PIN_HEIGHT: int = 18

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


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_threshold: float = 0.5) -> List[int]:
    """Non-Maximum Suppression simple."""
    if len(boxes) == 0:
        return []

    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = (x2 - x1) * (y2 - y1)
    order = scores.argsort()[::-1]
    keep = []

    while order.size > 0:
        i = order[0]
        keep.append(int(i))
        if order.size == 1:
            break

        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        w = np.maximum(0.0, xx2 - xx1)
        h = np.maximum(0.0, yy2 - yy1)
        inter = w * h
        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-6)
        inds = np.where(iou <= iou_threshold)[0]
        order = order[inds + 1]

    return keep


class BowlingDetector:

    def __init__(
        self,
        model_path: Optional[str] = None,
        pin_threshold: float = 0.35,
        ball_threshold: float = 0.5,
    ) -> None:
        self.pin_threshold = pin_threshold
        self.ball_threshold = ball_threshold
        self.infer_size = 480
        self.use_yolo = False
        self.model = None
        self._input_name: Optional[str] = None
        self._class_names: Dict[int, str] = {}
        self.pin_rois = dict(_PIN_ROIS)
        self.reference_frame: Optional[np.ndarray] = None
        self._prev_gray: Optional[np.ndarray] = None

        self._clahe = cv2.createCLAHE(
            clipLimit=_CLAHE_CLIP_LIMIT,
            tileGridSize=_CLAHE_TILE_GRID,
        )

        if ORT_AVAILABLE and model_path:
            model_file = Path(model_path)
            if model_file.exists():
                try:
                    providers = ["CPUExecutionProvider"]
                    self.model = ort.InferenceSession(
                        str(model_file), providers=providers
                    )
                    self._input_name = self.model.get_inputs()[0].name
                    meta = self.model.get_modelmeta()
                    names_str = meta.custom_metadata_map.get("names", "")
                    if names_str:
                        self._class_names = eval(names_str)
                    self.use_yolo = True
                    print(f"✅ Modelo ONNX cargado: {model_file}")
                    print(f"   Clases: {self._class_names}")
                except Exception as e:
                    print(f"⚠️  Error cargando ONNX: {e}")
            else:
                print(f"⚠️  Modelo no encontrado en {model_file}. Placeholder.")

        if not self.use_yolo:
            print("🔧 Modo placeholder activado.")

    def update_roi(self, pin_id: int, x: int, y: int, w: int, h: int) -> None:
        if not 1 <= pin_id <= 10:
            raise ValueError(f"pin_id debe estar entre 1 y 10.")
        self.pin_rois[pin_id] = (x, y, w, h)

    def set_reference_frame(self, frame: np.ndarray) -> None:
        self.reference_frame = frame.copy()

    def get_roi(self, pin_id: int) -> Tuple[int, int, int, int]:
        return self.pin_rois[pin_id]

    def get_all_rois(self) -> Dict[int, Tuple[int, int, int, int]]:
        return dict(self.pin_rois)

    # ── Detección de pinos ──────────────────────────────────

    def detect_pins(self, frame: np.ndarray) -> List[bool]:
        if frame is None or frame.size == 0:
            return [False] * 10
        if self.use_yolo and self._has_bowling_classes():
            return self.pins_from_boxes(self.run_yolo(frame))
        return self._detect_pins_placeholder(frame)

    def _preprocess_for_yolo(self, frame: np.ndarray) -> np.ndarray:
        if not _PREPROCESS_ENABLED or frame is None or frame.size == 0:
            return frame
        try:
            lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
            l, a, b = cv2.split(lab)
            l = self._clahe.apply(l)
            return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)
        except cv2.error:
            return frame

    def _prepare_input(self, frame: np.ndarray) -> np.ndarray:
        """Prepara el frame para inferencia ONNX (letterbox + normalización)."""
        frame_enh = self._preprocess_for_yolo(frame)
        h, w = frame_enh.shape[:2]
        size = self.infer_size

        scale = min(size / h, size / w)
        nh, nw = int(h * scale), int(w * scale)
        resized = cv2.resize(frame_enh, (nw, nh))

        canvas = np.full((size, size, 3), 114, dtype=np.uint8)
        top = (size - nh) // 2
        left = (size - nw) // 2
        canvas[top:top + nh, left:left + nw] = resized

        blob = canvas.astype(np.float32) / 255.0
        blob = blob.transpose(2, 0, 1)[np.newaxis]
        return blob

    def run_yolo(self, frame: np.ndarray) -> List[Tuple[int, int, int, int, str, float]]:
        if not self.use_yolo or self.model is None:
            return []

        h, w = frame.shape[:2]
        size = self.infer_size
        scale = min(size / h, size / w)
        nh, nw = int(h * scale), int(w * scale)
        top = (size - nh) // 2
        left = (size - nw) // 2

        blob = self._prepare_input(frame)
        outputs = self.model.run(None, {self._input_name: blob})
        preds = outputs[0]  # shape: (1, num_classes+4, num_detections)

        if preds.ndim == 3 and preds.shape[1] > preds.shape[2]:
            preds = preds.transpose(0, 2, 1)

        preds = preds[0]  # (num_detections, num_classes+4)

        boxes_out: List[Tuple[int, int, int, int, str, float]] = []
        if preds.shape[0] == 0:
            return boxes_out

        # Columnas: cx, cy, w, h, class_scores...
        cx = preds[:, 0]
        cy = preds[:, 1]
        bw = preds[:, 2]
        bh = preds[:, 3]
        scores_all = preds[:, 4:]

        class_ids = scores_all.argmax(axis=1)
        confs = scores_all[np.arange(len(scores_all)), class_ids]

        mask = confs >= 0.25
        cx, cy, bw, bh = cx[mask], cy[mask], bw[mask], bh[mask]
        class_ids, confs = class_ids[mask], confs[mask]

        x1 = ((cx - bw / 2) - left) / scale
        y1 = ((cy - bh / 2) - top) / scale
        x2 = ((cx + bw / 2) - left) / scale
        y2 = ((cy + bh / 2) - top) / scale

        x1 = np.clip(x1, 0, w).astype(int)
        y1 = np.clip(y1, 0, h).astype(int)
        x2 = np.clip(x2, 0, w).astype(int)
        y2 = np.clip(y2, 0, h).astype(int)

        raw_boxes = np.stack([x1, y1, x2, y2], axis=1).astype(float)
        keep = _nms(raw_boxes, confs, iou_threshold=0.5)

        for i in keep:
            name = self._class_names.get(int(class_ids[i]), f"cls{class_ids[i]}")
            boxes_out.append((
                int(x1[i]), int(y1[i]), int(x2[i]), int(y2[i]),
                name, float(confs[i]),
            ))

        return boxes_out

    def classify_boxes(self, boxes):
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
        de_pie, _ = self.classify_boxes(boxes)
        n = min(len(de_pie), 10)
        return [True] * n + [False] * (10 - n)

    def _detect_pins_placeholder(self, frame: np.ndarray) -> List[bool]:
        h, w = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        pins_standing: List[bool] = []
        for pin_id in range(1, 11):
            rx, ry, rw, rh = self.pin_rois[pin_id]
            x1, y1 = max(0, rx), max(0, ry)
            x2, y2 = min(w, rx + rw), min(h, ry + rh)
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

    # ── Detección de bola ───────────────────────────────────

    def detect_ball(self, frame: np.ndarray) -> bool:
        if frame is None or frame.size == 0:
            return False
        return self._detect_ball_motion(frame)

    def _detect_ball_motion(self, frame: np.ndarray) -> bool:
        h, w = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (7, 7), 0)
        roi_gray = gray[h // 2:, :]

        if self._prev_gray is None:
            self._prev_gray = roi_gray.copy()
            return False

        diff = cv2.absdiff(self._prev_gray, roi_gray)
        self._prev_gray = roi_gray.copy()
        _, thresh = cv2.threshold(diff, 25, 255, cv2.THRESH_BINARY)

        if cv2.countNonZero(thresh) / thresh.size > _MOTION_GLOBAL_MAX:
            return False

        thresh = cv2.dilate(thresh, None, iterations=2)
        contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        for cnt in contours:
            if cv2.contourArea(cnt) >= _MOTION_MIN_AREA:
                return True
        return False

    # ── Overlay de debug ────────────────────────────────────

    def draw_debug_overlay(self, frame, pins, ball_detected, boxes=None):
        output = frame.copy()

        if self.use_yolo:
            if boxes is None:
                boxes = self.run_yolo(frame)
            de_pie, caidos = self.classify_boxes(boxes)

            for x1, y1, x2, y2, conf, _ in de_pie:
                cv2.rectangle(output, (x1, y1), (x2, y2), (0, 255, 0), 2)
                cv2.putText(output, f"PIE {conf*100:.0f}%",
                            (x1, y1-8), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                            (0, 255, 0), 2, cv2.LINE_AA)

            for x1, y1, x2, y2, conf, _ in caidos:
                cv2.rectangle(output, (x1, y1), (x2, y2), (0, 0, 255), 2)
                cv2.putText(output, f"CAIDO {conf*100:.0f}%",
                            (x1, y1-8), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                            (0, 0, 255), 2, cv2.LINE_AA)

            mode_text = "ONNX"
        else:
            for pin_id in range(1, 11):
                rx, ry, rw, rh = self.pin_rois[pin_id]
                standing = pins[pin_id-1] if pin_id-1 < len(pins) else False
                color = (0, 255, 0) if standing else (0, 0, 255)
                cv2.rectangle(output, (rx, ry), (rx+rw, ry+rh), color, 2)
                cv2.putText(output, str(pin_id), (rx+rw//2-8, ry-6),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 2, cv2.LINE_AA)
            mode_text = "PLACEHOLDER"

        pinos_de_pie = sum(pins)
        cv2.putText(output, f"Pinos en pie: {pinos_de_pie}",
                    (10, 90), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                    (255, 255, 0), 2, cv2.LINE_AA)

        ball_text = "BOLA: SI" if ball_detected else "BOLA: NO"
        ball_color = (0, 255, 255) if ball_detected else (128, 128, 128)
        cv2.putText(output, ball_text, (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, ball_color, 2)

        cv2.putText(output, f"Modo: {mode_text}", (10, 60),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 200), 1)

        return output

    def _has_bowling_classes(self) -> bool:
        return "pin" in set(self._class_names.values())
