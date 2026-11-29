# CAMBIOS: USB con doble backend (V4L2 → DSHOW) + find_usb_cameras()
"""
Gestor de captura de video para las cámaras del sistema de boliche.

Cada cámara corre en su propio hilo para no bloquear el event-loop
de FastAPI. Soporta tres tipos de fuente:

    - int >= 0 → cámara USB local (ej. 0, 1)
    - str      → URL de stream remoto (ej. IP Webcam del celular)
    - int < 0  → cámara desactivada explícitamente (sin warnings)
    - si no se puede abrir → modo simulado con frames sintéticos

Corrección de rotación:
    Si la cámara entrega el video en portrait (vertical), se rota
    automáticamente a landscape antes de entregar los frames.
"""

import threading
import time
from typing import List, Optional, Union

import cv2
import numpy as np

SourceType = Union[int, str]

MAX_READ_FAILURES: int = 30
RECONNECT_DELAY: float = 2.0


def find_usb_cameras() -> List[int]:
    """
    Detecta qué índices USB tienen una cámara disponible.

    Prueba los índices 0 al 5 y retorna los que abren exitosamente.

    Returns:
        Lista de índices de cámaras USB disponibles.
        Ejemplo: [0, 1]
    """
    available: List[int] = []
    for idx in range(6):
        cap = cv2.VideoCapture(idx)
        if cap.isOpened():
            available.append(idx)
            print(f"🔍 Cámara USB detectada en índice {idx}")
        cap.release()
    return available


class CameraStream:
    """
    Hilo de captura continua para una cámara USB o stream remoto.

    Attributes:
        camera_index (SourceType): Índice USB (int) o URL (str).
        width (int): Ancho de salida de los frames.
        height (int): Alto de salida de los frames.
        fps (int): Frames por segundo objetivo.
        rotate (bool): Si True, rota 90° CW los frames (portrait → landscape).
    """

    def __init__(
        self,
        camera_index: SourceType,
        width: int = 640,
        height: int = 480,
        fps: int = 30,
        rotate: bool = False,
    ) -> None:
        self.camera_index: SourceType = camera_index
        self.width: int = width
        self.height: int = height
        self.fps: int = fps
        self.rotate: bool = rotate

        self._cap: Optional[cv2.VideoCapture] = None
        self._thread: Optional[threading.Thread] = None
        self._frame: Optional[np.ndarray] = None
        self._lock: threading.Lock = threading.Lock()
        self._running: bool = False
        self._simulated: bool = False
        self._read_failures: int = 0

    # ──────────────────────────────────────────────────────────
    # Propiedades
    # ──────────────────────────────────────────────────────────

    @property
    def is_remote(self) -> bool:
        """True si la fuente es una URL."""
        return isinstance(self.camera_index, str)

    @property
    def is_disabled(self) -> bool:
        """True si la cámara fue desactivada explícitamente (índice < 0)."""
        return isinstance(self.camera_index, int) and self.camera_index < 0

    @property
    def is_simulated(self) -> bool:
        """True si la cámara está en modo simulado."""
        return self._simulated

    @property
    def is_running(self) -> bool:
        """True si el hilo de captura está activo."""
        return self._running

    # ──────────────────────────────────────────────────────────
    # Ciclo de vida
    # ──────────────────────────────────────────────────────────

    def start(self) -> None:
        """Abre la fuente y arranca el hilo de captura."""
        if self.is_disabled:
            print(f"⏸️  Cámara {self.camera_index} desactivada. Usando simulado silencioso.")
            self._simulated = True
            self._running = True
            self._thread = threading.Thread(
                target=self._update_loop,
                daemon=True,
                name=f"CameraStream-{self.camera_index}",
            )
            self._thread.start()
            return

        if self._open_capture():
            pass  # El print del backend ya se hizo en _open_capture()
        else:
            print(
                f"⚠️  Fuente {self.camera_index} no disponible. "
                "Usando video simulado."
            )
            self._simulated = True

        self._running = True
        self._thread = threading.Thread(
            target=self._update_loop,
            daemon=True,
            name=f"CameraStream-{self.camera_index}",
        )
        self._thread.start()

    def stop(self) -> None:
        """Detiene la captura y libera los recursos."""
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._cap is not None:
            self._cap.release()
            self._cap = None
        print(f"🛑 Fuente {self.camera_index} detenida.")

    # ──────────────────────────────────────────────────────────
    # Acceso al frame
    # ──────────────────────────────────────────────────────────

    def get_frame(self) -> Optional[np.ndarray]:
        """
        Retorna el último frame capturado (thread-safe).

        Returns:
            Copia del frame actual o None si aún no hay frame.
        """
        with self._lock:
            if self._frame is None:
                return None
            return self._frame.copy()

    # ──────────────────────────────────────────────────────────
    # Apertura de la fuente
    # ──────────────────────────────────────────────────────────

    def _open_capture(self) -> bool:
        """
        Abre la fuente de video.

        Para USB (int >= 0) intenta primero CAP_V4L2 (Linux) y
        luego CAP_DSHOW (Windows/fallback). Imprime el backend usado.
        """
        if self.is_remote:
            self._cap = cv2.VideoCapture(self.camera_index)
            if not self._cap.isOpened():
                return False
            self._cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            print(f"✅ Fuente {self.camera_index} iniciada (remota)")
            return True

        # USB: intentar V4L2 primero, luego DSHOW
        backends = [
            ("CAP_V4L2", cv2.CAP_V4L2),
            ("CAP_DSHOW", cv2.CAP_DSHOW),
        ]

        for backend_name, backend_flag in backends:
            self._cap = cv2.VideoCapture(self.camera_index, backend_flag)
            if self._cap.isOpened():
                self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                self._cap.set(cv2.CAP_PROP_FPS, self.fps)
                self._cap.set(
                    cv2.CAP_PROP_FOURCC,
                    cv2.VideoWriter_fourcc(*"MJPG"),
                )
                print(
                    f"✅ Fuente {self.camera_index} iniciada "
                    f"con {backend_name}"
                )
                return True
            self._cap.release()

        return False

    def _reconnect(self) -> None:
        """Libera la captura actual y vuelve a abrir la fuente."""
        print(f"🔄 Reconectando fuente {self.camera_index}...")
        if self._cap is not None:
            self._cap.release()
        time.sleep(RECONNECT_DELAY)

        if self._open_capture():
            pass  # Print ya incluido en _open_capture()
        else:
            print(f"⚠️  Reconexión fallida para {self.camera_index}, reintentando...")

        self._read_failures = 0

    # ──────────────────────────────────────────────────────────
    # Loop interno del hilo
    # ──────────────────────────────────────────────────────────

    def _update_loop(self) -> None:
        """Loop continuo de lectura de frames."""
        while self._running:
            if self._simulated:
                self._generate_simulated_frame()
                time.sleep(1.0 / self.fps)
                continue

            ret, frame = self._cap.read()

            if not ret or frame is None:
                self._read_failures += 1
                if self._read_failures >= MAX_READ_FAILURES:
                    self._reconnect()
                else:
                    time.sleep(0.1)
                continue

            self._read_failures = 0
            frame = self._normalize(frame)

            with self._lock:
                self._frame = frame

    def _normalize(self, frame: np.ndarray) -> np.ndarray:
        """
        Corrige rotación y ajusta al tamaño configurado.

        Si rotate=True, gira 90° en sentido horario (portrait → landscape).
        """
        if self.rotate:
            frame = cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)

        h, w = frame.shape[:2]
        if (w, h) != (self.width, self.height):
            frame = cv2.resize(frame, (self.width, self.height))
        return frame

    def _generate_simulated_frame(self) -> None:
        """Genera un frame sintético con texto indicativo."""
        if self.is_disabled:
            # Frame completamente negro, sin texto, para cámara desactivada
            with self._lock:
                self._frame = np.zeros((self.height, self.width, 3), dtype=np.uint8)
            return

        rows = np.arange(self.height, dtype=np.float32)
        intensity = (30 + rows / self.height * 40).astype(np.uint8)

        frame = np.zeros((self.height, self.width, 3), dtype=np.uint8)
        frame[:, :, 0] = intensity[:, None]
        frame[:, :, 1] = intensity[:, None]
        frame[:, :, 2] = intensity[:, None] + 10

        cv2.putText(
            frame,
            f"CAMARA {self.camera_index} - SIMULADA",
            (50, self.height // 2 - 20),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (0, 255, 255),
            2,
            cv2.LINE_AA,
        )
        cv2.putText(
            frame,
            time.strftime("%H:%M:%S"),
            (50, self.height // 2 + 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (200, 200, 200),
            1,
            cv2.LINE_AA,
        )

        with self._lock:
            self._frame = frame