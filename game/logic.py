"""
Lógica de negocio del juego de boliche.

Gestiona el ciclo completo de una partida:
    - Crear partida con 1-4 jugadores
    - Registrar tiros (automáticos o manuales)
    - Validar chuzas y spares
    - Avanzar turnos entre jugadores y frames
    - Calcular puntajes y generar scoreboard

Puntaje: suma simple de pinos derribados (sin bonos oficiales).
"""

import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional

from game.models import Frame, Game, GameStatus, Player, Shot


class GameLogic:
    """
    Motor de reglas del juego de boliche.

    Mantiene el estado de la partida actual en memoria
    (sin base de datos, según restricciones del proyecto).

    Attributes:
        current_game (Optional[Game]): Partida activa o None.
    """

    def __init__(self) -> None:
        self.current_game: Optional[Game] = None

    # ──────────────────────────────────────────────────────────
    # Creación de partida
    # ──────────────────────────────────────────────────────────

    def new_game(self, team: str, players: List[str]) -> Game:
        """
        Crea una nueva partida con los jugadores indicados.

        Los nombres repetidos están permitidos: cada jugador se
        distingue por su player_id, y cada partida por su game_id
        y su fecha de inicio.

        Args:
            team: Nombre del equipo.
            players: Lista de nombres de jugadores (1-4).

        Returns:
            Objeto Game inicializado.

        Raises:
            ValueError: Si hay menos de 1 o más de 4 jugadores,
                        o si algún nombre está vacío.
        """
        if not 1 <= len(players) <= 4:
            raise ValueError(
                f"Número de jugadores inválido: {len(players)}. "
                "Debe ser entre 1 y 4."
            )

        cleaned = [p.strip() for p in players]
        if any(not p for p in cleaned):
            raise ValueError("Todos los nombres de jugadores deben ser no vacíos.")

        game_id = uuid.uuid4().hex[:8]
        player_objs = [
            Player(name=name, player_id=idx)
            for idx, name in enumerate(cleaned)
        ]

        game = Game(
            game_id=game_id,
            team_name=team.strip(),
            players=player_objs,
            status=GameStatus.IN_PROGRESS,
            started_at=datetime.now(timezone.utc).isoformat(),
        )

        self.current_game = game
        print(f"🎮 Nueva partida creada: {game_id} | Equipo: {team} | Jugadores: {len(players)}")
        return game

    # ──────────────────────────────────────────────────────────
    # Registro de tiros
    # ──────────────────────────────────────────────────────────

    def register_shot(self, knocked: int) -> Game:
        """
        Registra un tiro para el jugador actual.

        Lógica:
        - Tiro 1: si knocked == 10 → chuza, frame completo (sin tiro 2).
        - Tiro 2: suma de ambos tiros == 10 → spare.
        - Frame completo → avanzar al siguiente jugador o frame.

        Args:
            knocked: Número de pinos derribados (0-10).

        Returns:
            Game actualizado.

        Raises:
            ValueError: Si knocked fuera de rango o no hay partida activa.
            RuntimeError: Si la partida ya terminó.
        """
        if self.current_game is None:
            raise RuntimeError("No hay partida activa. Crear una con new_game().")

        if self.current_game.is_finished:
            raise RuntimeError("La partida ya terminó.")

        if not 0 <= knocked <= 10:
            raise ValueError(f"Pinos derribados fuera de rango: {knocked}")

        game = self.current_game
        player = game.current_player

        if player is None:
            raise RuntimeError("No hay jugador actual.")

        # Obtener o crear el frame actual
        if player.is_finished:
            raise RuntimeError(f"{player.name} ya completó sus 10 frames.")

        frame = player.current_frame
        if frame is None:
            frame = Frame(frame_number=len(player.frames) + 1)
            player.frames.append(frame)

        # Un frame nunca puede sumar más de 10 pinos: el tiro 2 solo
        # puede derribar los que quedaron de pie tras el tiro 1.
        restantes = 10 - frame.total_pins
        if knocked > restantes:
            print(
                f"⚠️  Tiro ajustado: {knocked} → {restantes} "
                f"(solo quedaban {restantes} pinos en pie)"
            )
            knocked = restantes

        # Crear el tiro
        shot = Shot(
            shot_number=frame.current_shot_number,
            pins_knocked=knocked,
        )
        frame.shots.append(shot)

        # Evaluar chuza / spare
        if shot.shot_number == 1 and knocked == 10:
            frame.is_strike = True
            print(f"🔥 ¡CHUZA! {player.name} - Frame {frame.frame_number}")
        elif shot.shot_number == 2 and frame.total_pins == 10:
            frame.is_spare = True
            print(f"✨ ¡SPARE! {player.name} - Frame {frame.frame_number}")

        # Si el frame está completo, avanzar
        if frame.is_complete:
            self._advance_turn(game)

        return game

    def _advance_turn(self, game: Game) -> None:
        """
        Avanza al siguiente turno: siguiente jugador o siguiente frame.

        Lógica:
        - Si hay más jugadores → siguiente jugador (mismo frame).
        - Si era el último jugador → siguiente frame (todos los jugadores).
        - Si era el frame 10 del último jugador → partida terminada.
        """
        # ¿Hay más jugadores en este frame?
        if game.current_player_idx < len(game.players) - 1:
            game.current_player_idx += 1
            print(f"➡️  Siguiente jugador: {game.current_player.name}")
        else:
            # Todos los jugadores terminaron este frame
            game.current_player_idx = 0

            # ¿Terminó la partida?
            if game.is_finished:
                game.status = GameStatus.FINISHED
                game.finished_at = datetime.now(timezone.utc).isoformat()
                print(f"🏁 Partida terminada: {game.game_id}")
            else:
                next_frame = game.current_frame_number
                print(f"➡️  Todos los jugadores avanzan al frame {next_frame}")

    # ──────────────────────────────────────────────────────────
    # Scoreboard
    # ──────────────────────────────────────────────────────────

    def get_scoreboard(self) -> Dict:
        """
        Genera el estado actual del juego para el frontend.

        Returns:
            Dict serializable con toda la información del scoreboard.
        """
        if self.current_game is None:
            return {"status": "no_game"}

        game = self.current_game
        current_player = game.current_player

        players_data = []
        for p in game.players:
            frames_data = []
            cumulative = 0
            for f in p.frames:
                cumulative += f.total_pins
                frames_data.append({
                    "frame_number": f.frame_number,
                    "shots": [
                        {"shot_number": s.shot_number, "pins": s.pins_knocked}
                        for s in f.shots
                    ],
                    "total": f.total_pins,
                    "cumulative": cumulative,
                    "is_strike": f.is_strike,
                    "is_spare": f.is_spare,
                    "is_complete": f.is_complete,
                })

            players_data.append({
                "player_id": p.player_id,
                "name": p.name,
                "frames": frames_data,
                "total_score": p.total_score,
                "strike_count": p.strike_count,
                "spare_count": p.spare_count,
                "is_finished": p.is_finished,
                "is_current": (
                    current_player is not None
                    and p.player_id == current_player.player_id
                ),
            })

        winner = game.winner
        scoreboard = {
            "game_id": game.game_id,
            "team_name": game.team_name,
            "status": game.status.name,
            "current_player": (
                {
                    "player_id": current_player.player_id,
                    "name": current_player.name,
                }
                if current_player
                else None
            ),
            "current_frame": game.current_frame_number,
            "current_shot": game.current_shot_number,
            "players": players_data,
            "is_finished": game.is_finished,
            "winner": (
                {"player_id": winner.player_id, "name": winner.name}
                if winner
                else None
            ),
            "started_at": game.started_at,
            "finished_at": game.finished_at,
        }

        return scoreboard

    # ──────────────────────────────────────────────────────────
    # Utilidades
    # ──────────────────────────────────────────────────────────

    def get_remaining_pins(self) -> int:
        """Retorna cuántos pinos quedan para el tiro actual."""
        if self.current_game is None:
            return 10
        player = self.current_game.current_player
        if player is None:
            return 10
        frame = player.current_frame
        if frame is None:
            return 10
        return 10 - frame.total_pins

    def get_current_game(self) -> Optional[Game]:
        """Retorna la partida actual o None."""
        return self.current_game

    def reset(self) -> None:
        """Reinicia el estado (útil para pruebas)."""
        self.current_game = None
        print("🔄 Estado del juego reiniciado.")