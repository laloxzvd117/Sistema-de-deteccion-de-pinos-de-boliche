"""
Máquina de estados para el ciclo de un tiro de boliche.

Gestiona el flujo completo de detección de un tiro:
    WAITING → BALL_DETECTED → SETTLING → SHOT_REGISTERED → WAITING

El estado SETTLING espera SETTLE_SECONDS para que la máquina
reponga/acomode los pinos antes de contar los derribados.

Uso:
    sm = ShotStateMachine()
    resultado = sm.update(ball_detected=True, pins_status=[True]*10)
    if resultado:
        print(f"Pinos derribados: {resultado['knocked']}")
"""

import time
from enum import Enum, auto
from typing import Dict, List, Optional


# ══════════════════════════════════════════════════════════════
# TIEMPOS DEL CICLO DEL TIRO  (ajustar aquí)
# ══════════════════════════════════════════════════════════════
# Segundos que se espera, tras pasar la bola, a que los pinos
# terminen de caer y la máquina los acomode. Durante este tiempo
# NO se cuenta nada.
SETTLE_SECONDS: float = 5.0

# Segundos mínimos entre un tiro y el siguiente.
COOLDOWN_SECONDS: float = 3.0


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
    ) -> None:
        self.state: ShotState = ShotState.WAITING
        self.settling_duration: float = settling_duration
        self.cooldown: float = cooldown
        self.shot_registered_timeout: float = shot_registered_timeout

        self._pins_before: List[bool] = [True] * 10
        self._settling_start: Optional[float] = None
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
        if ball_detected:
            # Verificar cooldown entre tiros
            if now - self._last_shot_time < self.cooldown:
                return None

            # Guardar estado de pinos en el momento exacto de detectar la bola
            self._pins_before = pins_status.copy()
            self.state = ShotState.BALL_DETECTED
            print("🎱 Bola detectada en el carril")

        return None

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
            self._settling_start = now
            print("⏳ Pinos asentándose...")

        return None

    def _handle_settling(
        self,
        pins_status: List[bool],
        now: float,
    ) -> Optional[Dict]:
        """
        Estado SETTLING: esperando que los pinos terminen de caer.

        Transición: si pasó settling_duration → SHOT_REGISTERED.
        Compara pinos antes y después para contar derribados.
        """
        if self._settling_start is None:
            self._settling_start = now
            return None

        elapsed = now - self._settling_start

        if elapsed >= self.settling_duration:
            standing_now = sum(1 for p in pins_status if p)

            # Obtener remaining_pins desde logic si hay callback
            if self._get_remaining is not None:
                self._remaining_pins = self._get_remaining()

            knocked = self._count_knocked(standing_now, self._remaining_pins)

            result = {
                "pins_before": self._pins_before.copy(),
                "pins_after": pins_status.copy(),
                "knocked": knocked,
                "timestamp": now,
                "forced": False,
            }

            self._pins_before = pins_status.copy()
            self._last_shot_time = now
            self._settling_start = None
            self.state = ShotState.SHOT_REGISTERED

            print(f"🎯 Tiro registrado: {knocked} pinos derribados "
                  f"(de pie: {standing_now}, quedaban: {self._remaining_pins})")
            return result

        return None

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
            print("✅ Listo para el siguiente tiro")

        return None

    # ──────────────────────────────────────────────────────────
    # Utilidades
    # ──────────────────────────────────────────────────────────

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