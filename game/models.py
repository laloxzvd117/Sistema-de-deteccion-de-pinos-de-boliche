"""
Modelos de datos del juego de boliche.

Define las estructuras de datos puros (dataclasses) que representan
el estado completo de una partida: jugadores, frames, tiros y juego.

Estas clases NO contienen lógica de negocio; solo datos.
La lógica vive en game/logic.py.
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
        shot_number (int): Número del tiro (1 o 2).
        pins_knocked (int): Pinos derribados en este tiro (0-10).
    """
    shot_number: int
    pins_knocked: int

    def __post_init__(self) -> None:
        """Validación básica después de la inicialización."""
        if self.shot_number not in (1, 2):
            raise ValueError(f"Número de tiro inválido: {self.shot_number}")
        if not 0 <= self.pins_knocked <= 10:
            raise ValueError(
                f"Pinos derribados fuera de rango: {self.pins_knocked}"
            )


@dataclass
class Frame:
    """
    Representa un frame (turno) de un jugador.

    Cada frame tiene máximo 2 tiros, excepto cuando hay chuza
    en el tiro 1 (solo 1 tiro).

    Attributes:
        frame_number (int): Número de frame (1-10).
        shots (List[Shot]): Tiros realizados en este frame.
        is_strike (bool): True si fue chuza (10 pinos en tiro 1).
        is_spare (bool): True si fue spare (10 pinos en 2 tiros).
    """
    frame_number: int
    shots: List[Shot] = field(default_factory=list)
    is_strike: bool = False
    is_spare: bool = False

    @property
    def total_pins(self) -> int:
        """Suma total de pinos derribados en este frame."""
        return sum(s.pins_knocked for s in self.shots)

    @property
    def is_complete(self) -> bool:
        """
        Indica si el frame está completo.

        Un frame está completo cuando:
        - Hubo chuza en el tiro 1 (solo 1 tiro), o
        - Se realizaron 2 tiros.
        """
        if self.is_strike:
            return True
        return len(self.shots) >= 2

    @property
    def current_shot_number(self) -> int:
        """
        Retorna el número del siguiente tiro a realizar.

        Returns:
            1 si no hay tiros, 2 si hay 1 tiro, 3 si el frame está completo.
        """
        return len(self.shots) + 1


@dataclass
class Player:
    """
    Representa un jugador en la partida.

    Attributes:
        name (str): Nombre del jugador.
        player_id (int): ID único del jugador (0-3).
        frames (List[Frame]): Lista de 10 frames del jugador.
    """
    name: str
    player_id: int
    frames: List[Frame] = field(default_factory=list)

    @property
    def total_score(self) -> int:
        """Puntaje total del jugador (suma simple de pinos)."""
        return sum(frame.total_pins for frame in self.frames)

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
        """Número de chuzas del jugador."""
        return sum(1 for f in self.frames if f.is_strike)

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
        """Retorna el número del tiro actual (1 o 2)."""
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
        Retorna el jugador ganador o None si hay empate/no terminó.

        Returns:
            Player con mayor puntaje o None.
        """
        if not self.is_finished:
            return None
        if not self.players:
            return None
        return max(self.players, key=lambda p: p.total_score)