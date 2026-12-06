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

# Segundos mínimos entre un tiro y el siguiente.
COOLDOWN_SECONDS: float = 3.0

# Disparo de respaldo: si la bola no se detecta pero los pinos de pie
# bajan al menos DROP_MIN_PINS y el conteo se sostiene DROP_CONFIRM_SECONDS,
# se inicia el asentamiento igual.
DROP_MIN_PINS: int = 2
DROP_CONFIRM_SECONDS: float = 0.7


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
