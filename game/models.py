"""
Modelos de datos del juego de boliche.

Define las estructuras de datos puros (dataclasses) que representan
el estado completo de una partida: jugadores, frames, tiros y juego.

Estas clases NO contienen lógica de negocio compleja; la lógica de
turnos y puntaje vive en game/logic.py. Las propiedades aquí solo
describen el estado estructural de cada frame (si está completo,
cuántos tiros admite, etc.).

Reglas aplicadas (boliche oficial de 10 pinos):
- Frames 1-9: hasta 2 tiros. Strike en el tiro 1 cierra el frame.
- Frame 10: hasta 3 tiros si hay strike o spare; si no, 2 tiros.
"""

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import List, Optional


class GameStatus(Enum):
    """Estados posibles de una partida."""
    SETUP = auto()
    IN_PROGRESS = auto()
    FINISHED = auto()


@dataclass
class Shot:
    """
    Representa un tiro individual dentro de un frame.

    Attributes:
        shot_number (int): Número del tiro (1, 2 o 3). El tiro 3 solo
            existe en el frame 10 cuando hubo strike o spare.
        pins_knocked (int): Pinos derribados en este tiro (0-10).
    """
    shot_number: int
    pins_knocked: int

    def __post_init__(self) -> None:
        """Validación básica después de la inicialización."""
        if self.shot_number not in (1, 2, 3):
            raise ValueError(f"Número de tiro inválido: {self.shot_number}")
        if not 0 <= self.pins_knocked <= 10:
            raise ValueError(
                f"Pinos derribados fuera de rango: {self.pins_knocked}"
            )


@dataclass
class Frame:
    """
    Representa un frame (turno) de un jugador.

    Frames 1-9: máximo 2 tiros (1 si hay strike).
    Frame 10: hasta 3 tiros cuando hay strike o spare.

    Attributes:
        frame_number (int): Número de frame (1-10).
        shots (List[Shot]): Tiros realizados en este frame.
        is_strike (bool): True si el primer tiro derribó los 10 pinos.
        is_spare (bool): True si los dos primeros tiros suman 10
            (sin haber sido strike).
    """
    frame_number: int
    shots: List[Shot] = field(default_factory=list)
    is_strike: bool = False
    is_spare: bool = False

    @property
    def is_tenth(self) -> bool:
        """True si es el décimo frame (reglas especiales)."""
        return self.frame_number == 10

    @property
    def total_pins(self) -> int:
        """Suma total de pinos derribados en este frame."""
        return sum(s.pins_knocked for s in self.shots)

    @property
    def is_complete(self) -> bool:
        """
        Indica si el frame está completo (ya no admite más tiros).

        Frames 1-9:
            - Strike en el tiro 1 → completo con 1 tiro.
            - En otro caso → completo con 2 tiros.

        Frame 10:
            - Strike o spare en los dos primeros tiros → 3 tiros.
            - Cuadro abierto (suma < 10) → 2 tiros.
        """
        if not self.is_tenth:
            if self.is_strike:
                return True
            return len(self.shots) >= 2

        # Frame 10
        n = len(self.shots)
        if n < 2:
            return False
        if n >= 3:
            return True
        # Exactamente 2 tiros: completo solo si NO hubo strike ni spare,
        # es decir, si no se ganó el tercer tiro.
        first = self.shots[0].pins_knocked
        second = self.shots[1].pins_knocked
        gano_tercero = first == 10 or (first + second) == 10
        return not gano_tercero

    @property
    def current_shot_number(self) -> int:
        """
        Retorna el número del siguiente tiro a realizar (1, 2 o 3).

        En el frame 10 puede llegar a 3.
        """
        return len(self.shots) + 1


@dataclass
class Player:
    """
    Representa un jugador en la partida.

    Attributes:
        name (str): Nombre del jugador.
        player_id (int): ID único del jugador (0-3).
        frames (List[Frame]): Lista de hasta 10 frames del jugador.
    """
    name: str
    player_id: int
    frames: List[Frame] = field(default_factory=list)

    @property
    def total_score(self) -> int:
        """
        Puntaje total OFICIAL del jugador, contando solo los bonos
        que ya se pueden calcular. Los frames con bono pendiente
        no suman hasta que existan los tiros necesarios.

        El cálculo real vive en game.logic (compute_frame_scores);
        esta propiedad lo reexpone para comodidad.
        """
        from game.logic import compute_frame_scores
        acumulados = compute_frame_scores(self.frames)
        # El último acumulado no-nulo es el total vigente.
        total = 0
        for valor in acumulados:
            if valor is not None:
                total = valor
        return total

    @property
    def current_frame(self) -> Optional[Frame]:
        """Retorna el frame actual del jugador o None si terminó."""
        if len(self.frames) == 0:
            return None
        current = self.frames[-1]
        if current.is_complete:
            return None  # Frame cerrado: toca uno nuevo o ya terminó
        return current

    @property
    def strike_count(self) -> int:
        """Número de strikes del jugador (incluye los del frame 10)."""
        count = 0
        for f in self.frames:
            if f.is_tenth:
                # En el 10 cualquier tiro de 10 pinos cuenta como strike.
                count += sum(1 for s in f.shots if s.pins_knocked == 10)
            elif f.is_strike:
                count += 1
        return count

    @property
    def spare_count(self) -> int:
        """Número de spares del jugador."""
        return sum(1 for f in self.frames if f.is_spare)

    @property
    def is_finished(self) -> bool:
        """True si el jugador completó sus 10 frames."""
        return len(self.frames) >= 10 and self.frames[-1].is_complete


@dataclass
class Game:
    """
    Representa el estado completo de una partida de boliche.

    Attributes:
        game_id (str): Identificador único de la partida.
        team_name (str): Nombre del equipo.
        players (List[Player]): Lista de 1-4 jugadores.
        status (GameStatus): Estado actual de la partida.
        current_player_idx (int): Índice del jugador actual.
        started_at (Optional[str]): Timestamp de inicio (ISO format).
        finished_at (Optional[str]): Timestamp de fin (ISO format).
    """
    game_id: str
    team_name: str
    players: List[Player]
    status: GameStatus = GameStatus.SETUP
    current_player_idx: int = 0
    started_at: Optional[str] = None
    finished_at: Optional[str] = None

    @property
    def current_player(self) -> Optional[Player]:
        """Retorna el jugador actual o None si la partida terminó."""
        if 0 <= self.current_player_idx < len(self.players):
            return self.players[self.current_player_idx]
        return None

    @property
    def current_frame_number(self) -> int:
        """
        Retorna el número del frame actual (1-10).

        Si el jugador actual no tiene frames, retorna 1.
        """
        player = self.current_player
        if player is None:
            return 1
        if len(player.frames) == 0:
            return 1
        current = player.frames[-1]
        if current.is_complete:
            return min(len(player.frames) + 1, 10)
        return current.frame_number

    @property
    def current_shot_number(self) -> int:
        """Retorna el número del tiro actual (1, 2 o 3)."""
        player = self.current_player
        if player is None:
            return 1
        current = player.current_frame
        if current is None:
            return 1
        return current.current_shot_number

    @property
    def is_finished(self) -> bool:
        """True si todos los jugadores terminaron sus 10 frames."""
        return all(p.is_finished for p in self.players)

    @property
    def winner(self) -> Optional[Player]:
        """
        Retorna el jugador ganador o None si no terminó.

        Returns:
            Player con mayor puntaje o None.
        """
        if not self.is_finished:
            return None
        if not self.players:
            return None
        return max(self.players, key=lambda p: p.total_score)
