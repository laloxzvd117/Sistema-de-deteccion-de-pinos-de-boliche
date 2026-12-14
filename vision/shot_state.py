"""
Máquina de estados para el ciclo de un tiro de boliche.

Gestiona el flujo completo de detección de un tiro:
    WAITING → BALL_DETECTED → SETTLING → SHOT_REGISTERED → WAITING

El estado SETTLING espera al menos SETTLE_SECONDS y a que el conteo de
pinos se mantenga estable STABLE_WINDOW_SECONDS (tope MAX_SETTLE_SECONDS)
antes de contar los derribados.

El conteo que se compara no es el del frame actual sino el valor más
frecuente de la última ventana SMOOTH_WINDOW_SECONDS, para que un
parpadeo del detector no reinicie la ventana de estabilidad.

Uso:
    sm = ShotStateMachine()
    resultado = sm.update(ball_detected=True, pins_status=[True]*10)
    if resultado:
        print(f"Pinos derribados: {resultado['knocked']}")
"""

import time
from collections import Counter, deque
from enum import Enum, auto
from typing import Deque, Dict, List, Optional, Tuple


# ══════════════════════════════════════════════════════════════
# TIEMPOS DEL CICLO DEL TIRO  (ajustar aquí)
# ══════════════════════════════════════════════════════════════
# Mínimo de espera tras pasar la bola, para que los pinos terminen
# de caer y el pinsetter los acomode. Durante este tiempo NO se cuenta.
SETTLE_SECONDS: float = 7.0

# Tras el mínimo, el conteo de pinos debe mantenerse igual este
# tiempo para confirmar que nada se mueve (cubre reacomodos).
STABLE_WINDOW_SECONDS: float = 2.0

# Tope de seguridad: si el conteo nunca se estabiliza, se registra igual.
MAX_SETTLE_SECONDS: float = 20.0

# Ventana sobre la que se toma el conteo más frecuente de pinos. Filtra
# el parpadeo del detector (una persona que cruza, un frame quemado).
SMOOTH_WINDOW_SECONDS: float = 1.0

# Segundos mínimos entre un tiro y el siguiente. Equivale a la "pausa
# de acomodo" tras cada tiro: el pinsetter baja a recolocar los pinos
# que quedaron en pie y, si se contaran durante ese ciclo, el tiro
# siguiente arrancaría con un rack inflado. 10 s cubren la máquina del
# Centro Deportivo Veracruzano. Si en algún tiro la máquina se traba,
# el botón de pausa manual del tablero sirve de válvula de escape.
COOLDOWN_SECONDS: float = 10.0

# Disparo de respaldo: si la bola no se detecta pero los pinos de pie
# bajan al menos DROP_MIN_PINS y el conteo se sostiene DROP_CONFIRM_SECONDS,
# se inicia el asentamiento igual.
DROP_MIN_PINS: int = 2
DROP_CONFIRM_SECONDS: float = 0.7


# ══════════════════════════════════════════════════════════════
# VALIDADOR TEMPORAL DE PINOS
# ══════════════════════════════════════════════════════════════
# Un pino solo se cuenta como "en pie" tras N segundos de detección
# continua (tolera huecos). Así se filtran falsos positivos de un
# frame suelto (parpadeo del modelo) sin esperar a la ventana de
# suavizado del state machine.
PIN_VALIDATION_SECONDS: float = 0.5   # Tiempo continuo para confirmar
PIN_LOSS_TOLERANCE: float = 0.7       # Tolerancia sin verlo antes de descartar
PIN_IOU_MATCH: float = 0.3            # IoU mínimo para considerar el mismo pino


def _box_iou(a: Tuple[int, int, int, int], b: Tuple[int, int, int, int]) -> float:
    """IoU entre dos cajas (x1, y1, x2, y2)."""
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
    inter = iw * ih
    if inter == 0:
        return 0.0
    ua = max(1, (ax2 - ax1) * (ay2 - ay1)) + max(1, (bx2 - bx1) * (by2 - by1)) - inter
    return inter / ua


class PinValidator:
    """
    Trackea cada pino individualmente por IoU y valida presencia continua.

    Un pino se considera "validado" (y cuenta en el conteo) solo después
    de ser detectado durante PIN_VALIDATION_SECONDS continuos. Si deja
    de verse más de PIN_LOSS_TOLERANCE segundos, se descarta.

    Esto convierte el ruido de "YOLO vio 7 pinos un frame, 9 al siguiente,
    8 otro" en un conteo estable basado en presencia real.
    """

    def __init__(
        self,
        validation_seconds: float = PIN_VALIDATION_SECONDS,
        loss_tolerance: float = PIN_LOSS_TOLERANCE,
        iou_threshold: float = PIN_IOU_MATCH,
    ) -> None:
        self.validation_seconds = validation_seconds
        self.loss_tolerance = loss_tolerance
        self.iou_threshold = iou_threshold
        # Cada pino tracked: dict con box, first_seen, last_seen, confirmed
        self._tracks: List[Dict] = []
        self._paused: bool = False

    def set_paused(self, paused: bool) -> None:
        """Durante la pausa de acomodo no se descartan pinos por "no verlos"
        (la máquina los tapa, no es que se cayeran). Solo se mantienen."""
        self._paused = paused

    def update(
        self,
        boxes: List[Tuple[int, int, int, int]],
        now: float,
    ) -> int:
        """
        Actualiza el estado con las cajas detectadas este frame.

        Returns:
            Número de pinos VALIDADOS (confirmados) actualmente en pie.
        """
        # 1. Emparejar cada caja nueva con el track más cercano por IoU.
        matched_tracks = set()
        for box in boxes:
            best_iou = 0.0
            best_idx = -1
            for i, track in enumerate(self._tracks):
                if i in matched_tracks:
                    continue
                iou = _box_iou(box, track["box"])
                if iou > best_iou:
                    best_iou = iou
                    best_idx = i
            if best_idx >= 0 and best_iou >= self.iou_threshold:
                # Mismo pino: actualizar caja y última vez visto.
                t = self._tracks[best_idx]
                t["box"] = box
                t["last_seen"] = now
                if not t["confirmed"] and (now - t["first_seen"]) >= self.validation_seconds:
                    t["confirmed"] = True
                matched_tracks.add(best_idx)
            else:
                # Pino nuevo: empieza período de validación.
                self._tracks.append({
                    "box": box,
                    "first_seen": now,
                    "last_seen": now,
                    "confirmed": False,
                })

        # 2. Descartar tracks que llevan mucho sin verse (salvo en pausa).
        if not self._paused:
            cutoff = now - self.loss_tolerance
            self._tracks = [t for t in self._tracks if t["last_seen"] >= cutoff]

        # 3. Contar solo los CONFIRMADOS (tope 10, por si YOLO ve de más).
        confirmed = sum(1 for t in self._tracks if t["confirmed"])
        return min(confirmed, 10)

    def reset(self) -> None:
        """Olvida todos los tracks (al cambiar de turno o reiniciar)."""
        self._tracks.clear()
        self._paused = False

    def validated_count(self) -> int:
        """Nº de pinos actualmente confirmados."""
        return min(sum(1 for t in self._tracks if t["confirmed"]), 10)


class ShotState(Enum):
    """Estados posibles de la máquina de estados del tiro."""
    WAITING = auto()
    BALL_DETECTED = auto()
    SETTLING = auto()
    SHOT_REGISTERED = auto()


class ShotStateMachine:
    """
    Máquina de estados finita para registrar tiros de boliche.

    Attributes:
        state (ShotState): Estado actual.
        settling_duration (float): Segundos de espera en SETTLING.
        cooldown (float): Segundos mínimos entre tiros consecutivos.
        shot_registered_timeout (float): Segundos máximos en SHOT_REGISTERED.
        _pins_before (List[bool]): Estado de pinos antes del tiro.
        _settling_start (Optional[float]): Timestamp de inicio de SETTLING.
        _last_shot_time (float): Timestamp del último tiro registrado.
    """

    def __init__(
        self,
        settling_duration: float = SETTLE_SECONDS,
        cooldown: float = COOLDOWN_SECONDS,
        shot_registered_timeout: float = 5.0,
        get_remaining_pins=None,
        stable_window: float = STABLE_WINDOW_SECONDS,
        max_settling: float = MAX_SETTLE_SECONDS,
        drop_min_pins: int = DROP_MIN_PINS,
        drop_confirm: float = DROP_CONFIRM_SECONDS,
        smooth_window: float = SMOOTH_WINDOW_SECONDS,
    ) -> None:
        self.state: ShotState = ShotState.WAITING
        self.settling_duration: float = settling_duration
        self.stable_window: float = stable_window
        self.max_settling: float = max_settling
        self.smooth_window: float = smooth_window
        self._count_samples: Deque[Tuple[float, int]] = deque()
        self.drop_min_pins: int = drop_min_pins
        self.drop_confirm: float = drop_confirm
        self._from_fallback: bool = False
        self._baseline: Optional[int] = None
        self._baseline_pins: List[bool] = [True] * 10
        self._watch_count: Optional[int] = None
        self._watch_since: float = 0.0
        self.cooldown: float = cooldown
        self.shot_registered_timeout: float = shot_registered_timeout

        self._pins_before: List[bool] = [True] * 10
        self._settling_start: Optional[float] = None
        self._last_count: Optional[int] = None
        self._stable_since: float = 0.0
        self._last_shot_time: float = 0.0
        self._remaining_pins: int = 10
        self._get_remaining = get_remaining_pins

    # ──────────────────────────────────────────────────────────
    # API principal
    # ──────────────────────────────────────────────────────────

    def update(
        self,
        ball_detected: bool,
        pins_status: List[bool],
    ) -> Optional[Dict]:
        """
        Actualiza la máquina de estados con nueva información de sensores.

        Args:
            ball_detected: True si la cámara del carril ve la bola.
            pins_status: Lista de 10 bool con estado actual de pinos.

        Returns:
            Dict con resultado del tiro si se registró, None en otro caso.
            Formato: {
                "pins_before": [...],
                "pins_after": [...],
                "knocked": int,
                "timestamp": float,
                "forced": bool
            }
        """
        now = time.time()
        self._push_count(sum(1 for p in pins_status if p), now)

        if self.state == ShotState.WAITING:
            return self._handle_waiting(ball_detected, pins_status, now)

        elif self.state == ShotState.BALL_DETECTED:
            return self._handle_ball_detected(ball_detected, pins_status, now)

        elif self.state == ShotState.SETTLING:
            return self._handle_settling(pins_status, now)

        elif self.state == ShotState.SHOT_REGISTERED:
            return self._handle_shot_registered(ball_detected, now)

        return None

    def reset(self) -> None:
        """Reinicia la máquina de estados a WAITING."""
        self.state = ShotState.WAITING
        self._pins_before = [True] * 10
        self._settling_start = None
        self._last_count = None
        self._from_fallback = False
        self._clear_watch()
        self._count_samples.clear()
        self._last_shot_time = 0.0
        self._remaining_pins = 10
        print("🔄 Máquina de estados reiniciada")

    def force_shot(self, pins_status: List[bool]) -> Dict:
        """
        Fuerza el registro de un tiro manualmente (bypass de visión).

        Útil cuando la detección automática falla o el jugador
        quiere corregir el resultado.

        Args:
            pins_status: Estado actual de los pinos.

        Returns:
            Dict con el resultado del tiro forzado.
        """
        standing_now = sum(1 for p in pins_status if p)
        knocked = self._count_knocked(standing_now, self._remaining_pins)
        result = {
            "pins_before": self._pins_before.copy(),
            "pins_after": pins_status.copy(),
            "knocked": knocked,
            "timestamp": now if (now := time.time()) else now,
            "forced": True,
        }
        self._remaining_pins = max(0, self._remaining_pins - knocked)
        self._pins_before = pins_status.copy()
        self._last_shot_time = time.time()
        self.state = ShotState.WAITING
        print(f"🔧 Tiro forzado manualmente: {knocked} pinos derribados")
        return result

    @property
    def current_state(self) -> ShotState:
        """Retorna el estado actual."""
        return self.state

    @property
    def current_state_name(self) -> str:
        """Retorna el nombre del estado actual como string."""
        return self.state.name

    @property
    def settle_progress(self) -> Optional[Dict[str, float]]:
        """Avance del asentamiento para la interfaz, o None fuera de SETTLING."""
        if self.state != ShotState.SETTLING or self._settling_start is None:
            return None
        return {
            "elapsed": round(time.time() - self._settling_start, 1),
            "min": self.settling_duration,
            "max": self.max_settling,
        }

    # ──────────────────────────────────────────────────────────
    # Handlers de estados
    # ──────────────────────────────────────────────────────────

    def _handle_waiting(
        self,
        ball_detected: bool,
        pins_status: List[bool],
        now: float,
    ) -> Optional[Dict]:
        """
        Estado WAITING: esperando que la bola entre al carril.

        Guarda el estado de pinos SOLO cuando se detecta la bola,
        no en cada frame, para evitar ruido de detección.

        Transición: si se detecta bola y pasó el cooldown → BALL_DETECTED.
        """
        in_cooldown = now - self._last_shot_time < self.cooldown

        if ball_detected:
            self._clear_watch()
            if in_cooldown:
                return None

            self._pins_before = pins_status.copy()
            self._from_fallback = False
            self.state = ShotState.BALL_DETECTED
            print("🎱 Bola detectada en el carril")
            return None

        if not in_cooldown and self._pin_drop_detected(pins_status, now):
            self._pins_before = self._baseline_pins.copy()
            self._from_fallback = True
            self._clear_watch()
            self.state = ShotState.SETTLING
            self._begin_settling(now)
            print("⚠️ Caída de pinos sin bola detectada, iniciando asentamiento")

        return None

    def _pin_drop_detected(self, pins_status: List[bool], now: float) -> bool:
        count = self._smoothed_count(sum(1 for p in pins_status if p))

        if count != self._watch_count:
            self._watch_count = count
            self._watch_since = now
            return False

        if now - self._watch_since < self.drop_confirm:
            return False

        if self._baseline is None or count > self._baseline:
            self._baseline = count
            self._baseline_pins = pins_status.copy()
            return False

        return self._baseline - count >= self.drop_min_pins

    def _clear_watch(self) -> None:
        self._baseline = None
        self._watch_count = None
        self._watch_since = 0.0

    def _handle_ball_detected(
        self,
        ball_detected: bool,
        pins_status: List[bool],
        now: float,
    ) -> Optional[Dict]:
        """
        Estado BALL_DETECTED: la bola está en movimiento hacia los pinos.

        Transición: cuando la bola ya no se ve → SETTLING.
        Inicia el timer de asentamiento.
        """
        if not ball_detected:
            self.state = ShotState.SETTLING
            self._begin_settling(now)
            print("⏳ Pinos asentándose...")

        return None

    def _begin_settling(self, now: float) -> None:
        self._settling_start = now
        self._last_count = None
        self._stable_since = now
        self._count_samples.clear()

    def _handle_settling(
        self,
        pins_status: List[bool],
        now: float,
    ) -> Optional[Dict]:
        """
        Estado SETTLING: esperando que los pinos terminen de caer.

        Transición → SHOT_REGISTERED cuando pasó el mínimo
        (settling_duration) Y el conteo lleva stable_window segundos
        sin cambiar, o cuando se alcanza max_settling.
        """
        if self._settling_start is None:
            self._begin_settling(now)
            return None

        standing_now = self._smoothed_count(sum(1 for p in pins_status if p))
        if standing_now != self._last_count:
            self._last_count = standing_now
            self._stable_since = now

        elapsed = now - self._settling_start
        stable = (
            elapsed >= self.settling_duration
            and now - self._stable_since >= self.stable_window
        )
        timed_out = elapsed >= self.max_settling

        if not (stable or timed_out):
            return None

        if self._get_remaining is not None:
            self._remaining_pins = self._get_remaining()

        knocked = self._count_knocked(standing_now, self._remaining_pins)
        reason = "estable" if stable else "timeout"

        if self._from_fallback and knocked == 0:
            self._settling_start = None
            self._last_count = None
            self._from_fallback = False
            self._clear_watch()
            self.state = ShotState.WAITING
            print("↩️ Disparo de respaldo descartado: los pinos no cambiaron")
            return None

        result = {
            "pins_before": self._pins_before.copy(),
            "pins_after": pins_status.copy(),
            "knocked": knocked,
            "timestamp": now,
            "forced": False,
            "trigger": "pines" if self._from_fallback else "bola",
            "settle_seconds": round(elapsed, 2),
            "settle_reason": reason,
        }

        self._pins_before = pins_status.copy()
        self._last_shot_time = now
        self._settling_start = None
        self._last_count = None
        self._from_fallback = False
        self.state = ShotState.SHOT_REGISTERED

        print(f"🎯 Tiro registrado: {knocked} pinos derribados "
              f"(de pie: {standing_now}, quedaban: {self._remaining_pins}, "
              f"{reason} a los {elapsed:.1f}s)")
        return result

    def _handle_shot_registered(
        self,
        ball_detected: bool,
        now: float,
    ) -> Optional[Dict]:
        """
        Estado SHOT_REGISTERED: tiro completado, volviendo a WAITING.

        Transición: si no hay bola en el carril O si pasó el timeout
        de seguridad (evita quedar atascado en modo placeholder).
        """
        time_since_shot = now - self._last_shot_time

        if not ball_detected or time_since_shot > self.shot_registered_timeout:
            self.state = ShotState.WAITING
            self._clear_watch()
            print("✅ Listo para el siguiente tiro")

        return None

    # ──────────────────────────────────────────────────────────
    # Utilidades
    # ──────────────────────────────────────────────────────────

    def _push_count(self, count: int, now: float) -> None:
        """Registra el conteo del frame y descarta lo que salió de la ventana."""
        self._count_samples.append((now, count))
        limit = now - self.smooth_window
        while self._count_samples and self._count_samples[0][0] < limit:
            self._count_samples.popleft()

    def _smoothed_count(self, fallback: int) -> int:
        """Conteo más frecuente de la ventana; ante empate, el más reciente."""
        if not self._count_samples:
            return fallback
        freq = Counter(c for _, c in self._count_samples)
        top = max(freq.values())
        for _, c in reversed(self._count_samples):
            if freq[c] == top:
                return c
        return fallback

    @staticmethod
    def _count_knocked(standing_now: int, remaining_pins: int = 10) -> int:
        """
        Calcula pinos derribados por sustracción simple.

        T1: knocked = 10 - pinos_de_pie_detectados
        T2: knocked = restantes_del_T1 - pinos_de_pie_detectados

        Args:
            standing_now: pinos detectados de pie por YOLO.
            remaining_pins: pinos que quedaban antes del tiro
                           (10 para T1, 10-knocked_T1 para T2).
        """
        return max(0, remaining_pins - standing_now)

    def set_remaining_pins(self, remaining: int) -> None:
        """
        Permite que logic.py informe cuántos pinos quedan
        al iniciar un nuevo frame o tiro.
        """
        self._remaining_pins = remaining
