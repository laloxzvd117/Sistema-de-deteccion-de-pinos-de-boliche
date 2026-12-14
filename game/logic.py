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


def _all_rolls(frames: List[Frame]) -> List[int]:
    """Aplana todos los tiros en una lista plana de pinos derribados."""
    rolls: List[int] = []
    for f in frames:
        for s in f.shots:
            rolls.append(s.pins_knocked)
    return rolls


def compute_frame_scores(frames: List[Frame]) -> List[Optional[int]]:
    """
    Calcula el puntaje acumulado OFICIAL por frame (bonos de boliche).

    Reglas:
        - Cuadro abierto: suma simple de los pinos del frame.
        - Spare: 10 + pinos del siguiente 1 tiro.
        - Strike: 10 + pinos de los siguientes 2 tiros.
        - Si el bono aún no tiene los tiros necesarios, el acumulado
          de ese frame (y los siguientes) queda en None (pendiente).

    El frame 10 es especial: lo que se derribe ahí ya incluye sus
    propios tiros extra, así que se suma tal cual (sin bonos futuros).

    Args:
        frames: Lista de frames del jugador (en orden, 1..10).

    Returns:
        Lista de acumulados, uno por frame. Cada elemento es un int
        (acumulado hasta ese frame) o None si está pendiente.
    """
    # Índice del primer tiro de cada frame dentro de la lista plana.
    rolls: List[int] = []
    frame_roll_start: List[int] = []
    for f in frames:
        frame_roll_start.append(len(rolls))
        for s in f.shots:
            rolls.append(s.pins_knocked)

    resultados: List[Optional[int]] = []
    acumulado = 0

    for i, frame in enumerate(frames):
        inicio = frame_roll_start[i]

        if frame.is_tenth:
            # El frame 10 se puntúa con sus propios tiros, sin mirar
            # frames futuros (no los hay). Solo cuenta si está completo.
            if frame.is_complete:
                puntos = frame.total_pins
            else:
                resultados.append(None)
                continue
        elif frame.is_strike:
            # Strike: 10 + los 2 tiros siguientes.
            bono = rolls[inicio + 1: inicio + 3]
            if len(bono) < 2:
                resultados.append(None)
                continue
            puntos = 10 + sum(bono)
        elif frame.is_spare:
            # Spare: 10 + el siguiente 1 tiro.
            bono = rolls[inicio + 2: inicio + 3]
            if len(bono) < 1:
                resultados.append(None)
                continue
            puntos = 10 + sum(bono)
        else:
            # Cuadro abierto: solo cuenta si tiene sus 2 tiros.
            if not frame.is_complete:
                resultados.append(None)
                continue
            puntos = frame.total_pins

        acumulado += puntos
        resultados.append(acumulado)

    return resultados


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

        # Validar el máximo de pinos que puede derribar este tiro.
        restantes = self._pins_remaining(frame)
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

        # Evaluar strike / spare (banderas para frames 1-9; el frame 10
        # se marca para que el marcador muestre los símbolos correctos).
        self._mark_strike_spare(frame)

        # Si el frame está completo, avanzar
        if frame.is_complete:
            self._advance_turn(game)

        return game

    @staticmethod
    def _pins_remaining(frame: Frame) -> int:
        """
        Pinos de pie que puede derribar el tiro actual.

        En frames 1-9 son los que quedaron tras el tiro previo.
        En el frame 10 los pinos se REPONEN tras un strike o un spare,
        por lo que el siguiente tiro vuelve a tener 10 disponibles.
        """
        if not frame.is_tenth:
            return 10 - frame.total_pins

        shots = frame.shots
        n = len(shots)
        if n == 0:
            return 10
        if n == 1:
            # Tiro 2: si el tiro 1 fue strike, se reponen los 10.
            return 10 if shots[0].pins_knocked == 10 else 10 - shots[0].pins_knocked
        if n == 2:
            # Tiro 3: se repone según cómo se ganó el tercer tiro.
            first, second = shots[0].pins_knocked, shots[1].pins_knocked
            if first == 10:
                # Primer tiro fue strike: el segundo empezó con 10 pinos.
                # Si el segundo también fue strike, se reponen de nuevo.
                return 10 if second == 10 else 10 - second
            # Primer y segundo tiro sumaron spare: se reponen los 10.
            return 10
        return 0

    @staticmethod
    def _mark_strike_spare(frame: Frame) -> None:
        """
        Marca las banderas is_strike / is_spare del frame.

        En frames 1-9:
            - is_strike: el tiro 1 derribó 10.
            - is_spare: los dos tiros suman 10 (sin strike).
        En el frame 10 las banderas se usan solo para los símbolos del
        marcador; el puntaje del 10 no depende de ellas.
        """
        shots = frame.shots
        if not shots:
            return

        if not frame.is_tenth:
            if len(shots) == 1 and shots[0].pins_knocked == 10:
                frame.is_strike = True
                print(f"🔥 ¡STRIKE! Frame {frame.frame_number}")
            elif len(shots) == 2 and frame.total_pins == 10 and not frame.is_strike:
                frame.is_spare = True
                print(f"✨ ¡SPARE! Frame {frame.frame_number}")
            return

        # Frame 10: marcar spare si los dos primeros tiros suman 10 sin
        # que el primero sea strike (para el símbolo "/").
        if (
            len(shots) >= 2
            and shots[0].pins_knocked != 10
            and (shots[0].pins_knocked + shots[1].pins_knocked) == 10
        ):
            frame.is_spare = True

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
    # Rehacer último tiro
    # ──────────────────────────────────────────────────────────

    def undo_last_shot(self) -> Dict:
        """
        Elimina el último tiro registrado y devuelve el estado anterior.

        Retrocede el turno al jugador que realizó ese tiro, para que
        pueda volver a tirar. Si el frame queda vacío tras quitar el
        tiro, también lo elimina. Reabre la partida si había terminado.

        Returns:
            Dict con información del tiro eliminado:
                {"player_id", "name", "frame", "shot", "pins"}

        Raises:
            RuntimeError: Si no hay partida activa o no hay tiros aún.
        """
        if self.current_game is None:
            raise RuntimeError("No hay partida activa.")

        game = self.current_game

        # Buscar el último jugador que tiró: recorremos los jugadores
        # hacia atrás desde el actual, para respetar el orden de turno.
        n = len(game.players)
        candidates = []
        start = game.current_player_idx
        for off in range(n):
            # Empieza en el jugador anterior al actual y sigue hacia atrás.
            idx = (start - 1 - off) % n
            candidates.append(idx)

        # Si la partida terminó, current_player_idx es 0 y el último que
        # tiró fue el jugador n-1. El bucle de arriba ya lo cubre.

        target_idx: Optional[int] = None
        target_frame: Optional[Frame] = None

        for idx in candidates:
            p = game.players[idx]
            if not p.frames:
                continue
            # Último frame con al menos un tiro
            for f in reversed(p.frames):
                if f.shots:
                    target_idx = idx
                    target_frame = f
                    break
            if target_frame is not None:
                break

        if target_idx is None or target_frame is None:
            raise RuntimeError("No hay tiros registrados que se puedan deshacer.")

        player = game.players[target_idx]

        # Quitar el último tiro de ese frame
        last_shot = target_frame.shots.pop()
        removed = {
            "player_id": player.player_id,
            "name": player.name,
            "frame": target_frame.frame_number,
            "shot": last_shot.shot_number,
            "pins": last_shot.pins_knocked,
        }

        # Si borramos el único tiro del frame, retiramos el frame también
        # (para que el jugador quede listo para re-crearlo en limpio).
        if not target_frame.shots and target_frame is player.frames[-1]:
            player.frames.pop()

        # Recalcular strike / spare tras quitar el tiro.
        target_frame.is_strike = False
        target_frame.is_spare = False
        if target_frame.shots:
            self._mark_strike_spare(target_frame)

        # Reabrir la partida si había terminado
        if game.status == GameStatus.FINISHED:
            game.status = GameStatus.IN_PROGRESS
            game.finished_at = None

        # Devolver el turno al jugador que acaba de perder su tiro
        game.current_player_idx = target_idx

        print(
            f"↩️  Rehacer: se quitó F{removed['frame']}T{removed['shot']} "
            f"({removed['pins']} pinos) de {player.name}"
        )
        return removed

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
            # Acumulados oficiales (None = bono pendiente).
            acumulados = compute_frame_scores(p.frames)

            frames_data = []
            for i, f in enumerate(p.frames):
                frames_data.append({
                    "frame_number": f.frame_number,
                    "shots": [
                        {"shot_number": s.shot_number, "pins": s.pins_knocked}
                        for s in f.shots
                    ],
                    "total": f.total_pins,
                    "cumulative": acumulados[i],  # int o null (pendiente)
                    "is_strike": f.is_strike,
                    "is_spare": f.is_spare,
                    "is_tenth": f.is_tenth,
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
        return self._pins_remaining(frame)

    def get_current_game(self) -> Optional[Game]:
        """Retorna la partida actual o None."""
        return self.current_game

    def reset(self) -> None:
        """Reinicia el estado (útil para pruebas)."""
        self.current_game = None
        print("🔄 Estado del juego reiniciado.")
