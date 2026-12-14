"""
Pipeline de visión para el sistema de boliche.

Corre en un hilo de fondo y conecta todas las piezas:
    camera.py (video) → detector.py (pinos/bola)
        → shot_state.py (ciclo del tiro)
            → game_logic (marcador) → excel_writer + WebSocket

Versión de una sola cámara:
    Usa el mismo frame para detectar pinos y bola (por movimiento).
"""

import asyncio
import threading
from collections import deque
import time
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from game.logic import GameLogic
from storage.excel_writer import ExcelWriter
from vision.camera import CameraStream
try:
    from vision.detector_onnx import BowlingDetector
except ImportError:
    from vision.detector import BowlingDetector
from vision.shot_state import PinValidator, ShotStateMachine

PROCESS_INTERVAL: float = 0.066  # ~15 FPS (suficiente para boliche, amigable con 2 carriles)
BALL_WINDOW: int = 5
BALL_MIN_HITS: int = 3


class VisionPipeline:
    """
    Hilo de fondo que procesa la cámara y registra tiros automáticamente.

    Usa una sola cámara: detecta pinos por ROI/YOLO y bola por movimiento
    sobre el mismo frame.
    """

    def __init__(
        self,
        camera: CameraStream,
        detector: BowlingDetector,
        game_logic: GameLogic,
        excel_writer: ExcelWriter,
        on_shot: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_turn: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self.camera: CameraStream = camera
        self.detector: BowlingDetector = detector
        self.game_logic: GameLogic = game_logic
        self.excel_writer: ExcelWriter = excel_writer
        self.state_machine: ShotStateMachine = ShotStateMachine(
            get_remaining_pins=game_logic.get_remaining_pins,
        )

        # Validador temporal: cada pino necesita 0.5 s de detección
        # continua para contar. Filtra falsos positivos de frames sueltos.
        self.pin_validator: PinValidator = PinValidator()

        self.on_shot: Optional[Callable[[Dict[str, Any]], None]] = on_shot
        self.on_turn: Optional[Callable[[Dict[str, Any]], None]] = on_turn

        self.last_pins: List[bool] = [True] * 10
        self.last_ball: bool = False

        self.last_boxes: list = []
        self._ball_hist: deque = deque(maxlen=BALL_WINDOW)
        self._blocked_game: Any = None

        # El pipeline arranca pausado: la visión no cuenta tiros hasta
        # que el frontend termina la cuenta regresiva y llama a resume().
        self._paused: bool = True

        self._lock: threading.Lock = threading.Lock()
        self._running: bool = False
        self._thread: Optional[threading.Thread] = None

    def pause(self) -> None:
        """Detiene el conteo de tiros sin apagar el hilo de visión."""
        self._paused = True
        # En pausa el validador no descarta pinos por "no verlos":
        # la máquina está moviendo cosas y los pinos quedan tapados.
        self.pin_validator.set_paused(True)

    def resume(self) -> None:
        """Reanuda el conteo de tiros tras la cuenta regresiva.

        Es idempotente: si hay varias pestañas abiertas, cada una llama
        a /api/resume al terminar su cuenta y solo la primera surte efecto.
        """
        if not self._paused:
            return
        with self._lock:
            self._ball_hist.clear()
            self.last_ball = False
        self.state_machine.reset()
        # Al reanudar, el validador olvida el rack anterior: la máquina
        # acaba de mover pinos y los que estaban "validados" ya no sirven.
        self.pin_validator.reset()
        self.pin_validator.set_paused(False)
        self._paused = False

    @property
    def is_paused(self) -> bool:
        return self._paused

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._loop,
            daemon=True,
            name="VisionPipeline",
        )
        self._thread.start()
        print("Pipeline de vision iniciado")

    def stop(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        print("Pipeline de vision detenido")

    def get_vision_status(self) -> Dict[str, Any]:
        """Estado de visión para el frontend, con avance del asentamiento."""
        sm = self.state_machine
        status: Dict[str, Any] = {"state": sm.current_state_name}
        progress = sm.settle_progress
        if progress is not None:
            status["settle_elapsed"] = progress["elapsed"]
            status["settle_min"] = progress["min"]
        return status

    def render_frame(self, frame: np.ndarray) -> np.ndarray:
        """Dibuja las últimas detecciones sobre el frame más reciente de la cámara."""
        with self._lock:
            pins, ball, boxes = self.last_pins, self.last_ball, self.last_boxes
        return self.detector.draw_debug_overlay(frame, pins, ball, boxes)

    def _loop(self) -> None:
        while self._running:
            try:
                self._process_once()
            except Exception as e:
                print(f"Error en pipeline: {e}")
            time.sleep(PROCESS_INTERVAL)

    def _process_once(self) -> None:
        """Procesa un ciclo: detecta pinos y bola sobre el mismo frame."""
        frame = self.camera.get_frame()
        if frame is None:
            return

        det = self.detector
        now = time.time()
        if det.use_yolo and det._has_bowling_classes():
            boxes = det.run_yolo(frame)
            # Cajas de pinos de pie (solo las clasificadas como "pie").
            de_pie, _ = det.classify_boxes(boxes)
            pin_boxes = [(x1, y1, x2, y2) for x1, y1, x2, y2, _, _ in de_pie]
            # Validador: solo cuenta pinos con 0.5 s de detección continua.
            validated = self.pin_validator.update(pin_boxes, now)
            pins = [True] * validated + [False] * (10 - validated)
        else:
            boxes = []
            pins = det.detect_pins(frame)

        self._ball_hist.append(det.detect_ball(frame))
        ball = sum(self._ball_hist) >= BALL_MIN_HITS

        with self._lock:
            self.last_pins = pins
            self.last_ball = ball
            self.last_boxes = boxes

        # En pausa seguimos mostrando el video y las detecciones,
        # pero no avanzamos la máquina de estados ni contamos tiros.
        if self._paused:
            return

        game = self.game_logic.current_game
        if game is None or game is self._blocked_game:
            return

        result = self.state_machine.update(
            ball_detected=ball,
            pins_status=pins,
        )

        if result is not None:
            self._register_detected_shot(result)

    def _register_detected_shot(self, result: Dict[str, Any]) -> None:
        game = self.game_logic.current_game
        if game is None or game.current_player is None:
            print("Tiro detectado sin partida activa. Ignorado.")
            return

        player = game.current_player
        frame_obj = player.current_frame
        frame_number = (
            frame_obj.frame_number if frame_obj else len(player.frames) + 1
        )
        shot_number = frame_obj.current_shot_number if frame_obj else 1
        knocked = result["knocked"]

        # Antes del tiro: ¿quién tiraba y en qué frame/tiro?
        before = {
            "player_id": player.player_id,
            "name": player.name,
            "frame": frame_number,
            "shot": shot_number,
        }

        try:
            updated = self.game_logic.register_shot(knocked=knocked)
        except (RuntimeError, ValueError) as e:
            print(f"Tiro ignorado: {e}")
            self._blocked_game = game
            return

        self.excel_writer.write_shot(
            game=updated,
            player_name=player.name,
            player_id=player.player_id,
            frame_number=frame_number,
            shot_number=shot_number,
            knocked=knocked,
        )

        if self.on_shot is not None:
            self.on_shot(self.game_logic.get_scoreboard())

        # Tras cada tiro pausamos la visión y pedimos al frontend que
        # muestre el aviso + cuenta regresiva del siguiente tiro.
        self.pause()
        if self.on_turn is not None:
            self.on_turn(self._build_turn_event(before, updated))

    def _build_turn_event(
        self, before: Dict[str, Any], game: Any
    ) -> Dict[str, Any]:
        """Describe qué sigue tras un tiro, para el aviso del frontend."""
        if game.is_finished or game.current_player is None:
            return {"kind": "finished"}

        nxt = game.current_player
        frame_number = game.current_frame_number
        shot_number = game.current_shot_number

        same_player = nxt.player_id == before["player_id"]
        new_round = frame_number != before["frame"]

        if not same_player:
            kind = "next_player"
        elif new_round:
            kind = "next_round"
        else:
            kind = "next_shot"

        return {
            "kind": kind,
            "player_id": nxt.player_id,
            "name": nxt.name,
            "frame": frame_number,
            "shot": shot_number,
        }
