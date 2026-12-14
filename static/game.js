"""
Escritor y exportador de archivos Excel para el sistema de boliche.

Formato tipo marcador tradicional: una fila por jugador con 10 frames,
cada frame con sus tiros (X / número) y acumulado debajo.
"""

from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from game.logic import compute_frame_scores
from game.models import Frame, Game


AZUL_FUERTE = "2F5496"
AZUL_CLARO = "4A90D9"
BLANCO = "FFFFFF"
VERDE_GANADOR = "90EE90"
GRIS_BORDE = "808080"


class ExcelWriter:
    """Gestor de archivos Excel con formato de marcador de boliche."""

    def __init__(self, exports_dir: str = "exports") -> None:
        self.exports_dir: Path = Path(exports_dir)
        self.exports_dir.mkdir(exist_ok=True)
        self.current_file: Optional[Path] = None
        self.workbook: Optional[Workbook] = None

    # ──────────────────────────────────────────────────────────
    # Inicialización
    # ──────────────────────────────────────────────────────────

    def start_game_file(self, game: Game) -> Path:
        """Crea el archivo Excel para una nueva partida."""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_team = "".join(
            c if c.isalnum() or c in (" ", "-", "_") else ""
            for c in game.team_name
        ).strip().replace(" ", "_")
        filename = f"partida_{timestamp}_{safe_team}.xlsx"
        filepath = self.exports_dir / filename

        wb = Workbook()
        ws = wb.active
        ws.title = "Marcador"

        self._init_scoreboard(ws, game)

        # Hoja de detalle como respaldo tiro por tiro
        ws_det = wb.create_sheet("Detalle")
        self._write_detail_headers(ws_det)

        wb.save(filepath)
        self.current_file = filepath
        self.workbook = wb

        print(f"📊 Archivo Excel creado: {filepath}")
        return filepath

    # ──────────────────────────────────────────────────────────
    # Marcador
    # ──────────────────────────────────────────────────────────

    def _init_scoreboard(self, ws, game: Game) -> None:
        """Dibuja la estructura del marcador vacía."""
        ws["B2"] = "NÚMERO DE JUGADORES ►"
        ws["B2"].font = Font(bold=True, size=11)
        ws["B2"].alignment = Alignment(horizontal="right", vertical="center")
        ws["C2"] = len(game.players)
        ws["C2"].font = Font(bold=True, size=12)
        ws["C2"].alignment = Alignment(horizontal="center", vertical="center")

        ws.row_dimensions[2].height = 22
        ws.column_dimensions["A"].width = 3
        ws.column_dimensions["B"].width = 18

        # Frames 1-10: dos columnas por frame + 2 para el 10 (3 celdas)
        col = 3
        for frame_num in range(1, 11):
            ancho = 3 if frame_num == 10 else 2
            for offset in range(ancho):
                letra = get_column_letter(col + offset)
                ws.column_dimensions[letra].width = 5
            col += ancho

        # Columna TOTAL
        ws.column_dimensions[get_column_letter(col)].width = 9

        # Pintar cada jugador
        for idx, player in enumerate(game.players):
            self._draw_player_row(ws, player, idx, game)

    def _player_row_start(self, idx: int) -> int:
        """Primera fila del bloque del jugador idx (0-based)."""
        return 4 + idx * 4

    def _draw_player_row(self, ws, player, idx: int, game: Game) -> None:
        """Pinta la fila completa del jugador: header + tiros + acumulado."""
        fila = self._player_row_start(idx)

        # Celda del nombre: dos filas, con fondo azul
        etiqueta = self._player_label(player, game)
        ws.cell(row=fila, column=2, value=f"LÍNEA {idx + 1}").font = Font(
            bold=True, color=BLANCO, size=11
        )
        ws.cell(row=fila, column=2).fill = PatternFill(
            "solid", fgColor=AZUL_FUERTE
        )
        ws.cell(row=fila, column=2).alignment = Alignment(
            horizontal="center", vertical="center"
        )
        ws.cell(row=fila, column=2).border = self._borde_grueso()

        ws.cell(row=fila + 1, column=2, value=etiqueta).font = Font(
            bold=True, color=BLANCO, size=11
        )
        ws.cell(row=fila + 1, column=2).fill = PatternFill(
            "solid", fgColor=AZUL_CLARO
        )
        ws.cell(row=fila + 1, column=2).alignment = Alignment(
            horizontal="center", vertical="center"
        )
        ws.cell(row=fila + 1, column=2).border = self._borde_grueso()
        ws.merge_cells(
            start_row=fila + 1, start_column=2,
            end_row=fila + 2, end_column=2,
        )

        # Encabezados 1-10 en la fila superior
        col = 3
        for frame_num in range(1, 11):
            ancho = 3 if frame_num == 10 else 2
            celda = ws.cell(row=fila, column=col, value=frame_num)
            celda.font = Font(bold=True, color=BLANCO, size=11)
            celda.fill = PatternFill("solid", fgColor=AZUL_CLARO)
            celda.alignment = Alignment(horizontal="center", vertical="center")
            celda.border = self._borde_grueso()
            if ancho > 1:
                ws.merge_cells(
                    start_row=fila, start_column=col,
                    end_row=fila, end_column=col + ancho - 1,
                )
                for off in range(1, ancho):
                    ws.cell(row=fila, column=col + off).border = self._borde_grueso()
            col += ancho

        # Columna TOTAL
        total_col = col
        total_cell = ws.cell(row=fila, column=total_col, value="TOTAL")
        total_cell.font = Font(bold=True, color=BLANCO, size=11)
        total_cell.fill = PatternFill("solid", fgColor=AZUL_FUERTE)
        total_cell.alignment = Alignment(horizontal="center", vertical="center")
        total_cell.border = self._borde_grueso()
        ws.merge_cells(
            start_row=fila, start_column=total_col,
            end_row=fila, end_column=total_col,
        )
        # Celda grande del total (combinar 2 filas)
        ws.merge_cells(
            start_row=fila + 1, start_column=total_col,
            end_row=fila + 2, end_column=total_col,
        )
        ws.cell(row=fila + 1, column=total_col).alignment = Alignment(
            horizontal="center", vertical="center"
        )
        ws.cell(row=fila + 1, column=total_col).font = Font(bold=True, size=14)
        for r in (fila + 1, fila + 2):
            ws.cell(row=r, column=total_col).border = self._borde_grueso()

        # Dejar las celdas de tiros y acumulados vacías pero con bordes
        col = 3
        for frame_num in range(1, 11):
            ancho = 3 if frame_num == 10 else 2
            for off in range(ancho):
                tiro_cell = ws.cell(row=fila + 1, column=col + off)
                tiro_cell.alignment = Alignment(
                    horizontal="center", vertical="center"
                )
                tiro_cell.font = Font(bold=True, size=11)
                tiro_cell.border = self._borde_fino()

            acum_cell = ws.cell(row=fila + 2, column=col)
            acum_cell.alignment = Alignment(
                horizontal="center", vertical="center"
            )
            acum_cell.font = Font(size=11)
            acum_cell.border = self._borde_fino()
            if ancho > 1:
                ws.merge_cells(
                    start_row=fila + 2, start_column=col,
                    end_row=fila + 2, end_column=col + ancho - 1,
                )
                for off in range(1, ancho):
                    ws.cell(row=fila + 2, column=col + off).border = self._borde_fino()
            col += ancho

        ws.row_dimensions[fila].height = 20
        ws.row_dimensions[fila + 1].height = 24
        ws.row_dimensions[fila + 2].height = 20

    # ──────────────────────────────────────────────────────────
    # Escritura de tiros
    # ──────────────────────────────────────────────────────────

    def write_shot(
        self,
        game: Game,
        player_name: str,
        frame_number: int,
        shot_number: int,
        knocked: int,
        player_id: Optional[int] = None,
    ) -> None:
        """Actualiza el marcador con el tiro recién registrado."""
        if self.current_file is None or not self.current_file.exists():
            self.start_game_file(game)

        wb = load_workbook(self.current_file)
        ws = wb["Marcador"]

        # Localizar jugador
        if player_id is not None:
            player = next(
                (p for p in game.players if p.player_id == player_id),
                None,
            )
        else:
            player = next(
                (p for p in game.players if p.name == player_name),
                None,
            )

        if player is None:
            wb.save(self.current_file)
            return

        idx = game.players.index(player)
        self._refresh_player_row(ws, player, idx, game)

        # Detalle
        self._write_detail_row(
            wb, game, player, frame_number, shot_number, knocked,
        )

        wb.save(self.current_file)
        self.workbook = wb

        etiqueta = self._player_label(player, game)
        acumulado = player.total_score
        print(
            f"📝 Excel ← {etiqueta} | F{frame_number} T{shot_number} "
            f"| {knocked} pinos | Acum: {acumulado}"
        )

    def _refresh_player_row(self, ws, player, idx: int, game: Game) -> None:
        """Vuelve a pintar los tiros y acumulados oficiales del jugador."""
        fila = self._player_row_start(idx)
        col = 3

        # Acumulados oficiales (None = bono pendiente).
        acumulados = compute_frame_scores(player.frames)

        for frame_num in range(1, 11):
            ancho = 3 if frame_num == 10 else 2
            frame = (
                player.frames[frame_num - 1]
                if frame_num - 1 < len(player.frames)
                else None
            )

            # Limpiar celdas del frame
            for off in range(ancho):
                ws.cell(row=fila + 1, column=col + off, value=None)

            if frame is not None:
                simbolos = self._frame_symbols(frame, frame_num)
                for off, simbolo in enumerate(simbolos[:ancho]):
                    ws.cell(row=fila + 1, column=col + off, value=simbolo)

                acum = acumulados[frame_num - 1]
                # Un acumulado None (bono pendiente) se deja en blanco.
                ws.cell(row=fila + 2, column=col, value=acum)
            else:
                ws.cell(row=fila + 2, column=col, value=None)

            col += ancho

        # Total general
        ws.cell(row=fila + 1, column=col, value=player.total_score)

    @staticmethod
    def _frame_symbols(frame: Frame, frame_num: int) -> list:
        """
        Devuelve los símbolos a mostrar en las celdas del frame.

        Frames 1-9: hasta 2 símbolos (X cierra el frame).
        Frame 10: hasta 3 símbolos; los pinos se reponen tras un
        strike o spare, así que un spare se mide contra el tiro previo.
        """
        if not frame.shots:
            return []

        if frame_num < 10:
            simbolos = []
            s1 = frame.shots[0].pins_knocked
            if s1 == 10:
                return ["X", ""]  # strike cierra el frame
            simbolos.append("-" if s1 == 0 else str(s1))
            if len(frame.shots) >= 2:
                s2 = frame.shots[1].pins_knocked
                if s1 + s2 == 10:
                    simbolos.append("/")
                elif s2 == 0:
                    simbolos.append("-")
                else:
                    simbolos.append(str(s2))
            return simbolos

        # Frame 10: cada tiro se evalúa contra los pinos de pie que tenía.
        simbolos = []
        standing = 10
        for i, shot in enumerate(frame.shots):
            p = shot.pins_knocked
            if p == 10 and standing == 10:
                simbolos.append("X")
                standing = 10  # se reponen
            elif p == standing:
                simbolos.append("/")  # spare: completó los de pie
                standing = 10  # se reponen
            elif p == 0:
                simbolos.append("-")
                standing -= p
            else:
                simbolos.append(str(p))
                standing -= p
            # Si no se completó el set, el siguiente tiro ve lo que queda.
            if simbolos[-1] not in ("X", "/"):
                if standing <= 0:
                    standing = 10
        return simbolos

    # ──────────────────────────────────────────────────────────
    # Rehacer último tiro
    # ──────────────────────────────────────────────────────────

    def undo_shot(
        self,
        game: Game,
        player_id: int,
        frame_number: int,
        shot_number: int,
        pins: int,
    ) -> None:
        """
        Refleja en el Excel que se rehízo un tiro.

        - Vuelve a pintar la fila del jugador afectado (los tiros ya
          no están en memoria, así que las celdas quedan en blanco
          automáticamente).
        - Deja constancia en la hoja "Detalle" con una fila marcada
          como UNDO.
        """
        if self.current_file is None or not self.current_file.exists():
            return

        wb = load_workbook(self.current_file)
        ws = wb["Marcador"]

        player = next(
            (p for p in game.players if p.player_id == player_id), None,
        )
        if player is None:
            wb.save(self.current_file)
            return

        idx = game.players.index(player)
        self._refresh_player_row(ws, player, idx, game)

        # Dejar constancia en Detalle
        if "Detalle" not in wb.sheetnames:
            ws_det = wb.create_sheet("Detalle")
            self._write_detail_headers(ws_det)
        ws_det = wb["Detalle"]
        row = ws_det.max_row + 1
        data = [
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            game.game_id,
            game.team_name,
            self._player_label(player, game),
            frame_number,
            shot_number,
            f"UNDO (-{pins})",
            player.total_score,
        ]
        for col_idx, value in enumerate(data, start=1):
            cell = ws_det.cell(row=row, column=col_idx, value=value)
            cell.alignment = Alignment(horizontal="center")
            cell.font = Font(italic=True, color="B00020")

        wb.save(self.current_file)
        self.workbook = wb

        print(
            f"↩️  Excel: tiro deshecho en {self._player_label(player, game)} "
            f"F{frame_number}T{shot_number} ({pins} pinos)"
        )

    # ──────────────────────────────────────────────────────────
    # Hoja de detalle (respaldo)
    # ──────────────────────────────────────────────────────────

    def _write_detail_headers(self, ws) -> None:
        headers = [
            "Fecha", "Partida", "Equipo", "Jugador",
            "Frame", "Tiro", "Pinos", "Acumulado",
        ]
        header_font = Font(bold=True, color=BLANCO)
        header_fill = PatternFill("solid", fgColor=AZUL_FUERTE)
        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=col_idx, value=h)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
        for col in range(1, 9):
            ws.column_dimensions[get_column_letter(col)].width = 15

    def _write_detail_row(
        self, wb, game: Game, player, frame_number: int,
        shot_number: int, knocked: int,
    ) -> None:
        if "Detalle" not in wb.sheetnames:
            ws = wb.create_sheet("Detalle")
            self._write_detail_headers(ws)
        ws = wb["Detalle"]
        row = ws.max_row + 1
        data = [
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            game.game_id,
            game.team_name,
            self._player_label(player, game),
            frame_number,
            shot_number,
            knocked,
            player.total_score,
        ]
        for col_idx, value in enumerate(data, start=1):
            cell = ws.cell(row=row, column=col_idx, value=value)
            cell.alignment = Alignment(horizontal="center")

    # ──────────────────────────────────────────────────────────
    # Exportación final
    # ──────────────────────────────────────────────────────────

    def export_summary(self, game: Game) -> Path:
        """Resalta al ganador en el marcador y agrega metadata al final."""
        if self.current_file is None:
            self.start_game_file(game)

        wb = load_workbook(self.current_file)
        ws = wb["Marcador"]

        # Refrescar todas las filas por si quedó algo pendiente
        for idx, player in enumerate(game.players):
            self._refresh_player_row(ws, player, idx, game)

        # Resaltar ganador
        winner = game.winner
        if winner:
            idx = game.players.index(winner)
            fila = self._player_row_start(idx)
            total_col = 3 + 2 * 9 + 3  # última columna (frame 10 ocupa 3)
            for r in (fila + 1, fila + 2):
                cell = ws.cell(row=r, column=total_col)
                cell.font = Font(bold=True, size=14, color="006400")
                cell.fill = PatternFill("solid", fgColor=VERDE_GANADOR)

        # Metadata debajo del marcador
        meta_row = self._player_row_start(len(game.players)) + 2
        for i, (label, value) in enumerate([
            ("Partida:", game.game_id),
            ("Equipo:", game.team_name),
            ("Inicio:", game.started_at or "N/A"),
            ("Fin:", game.finished_at or "N/A"),
        ]):
            ws.cell(row=meta_row + i, column=2, value=label).font = Font(bold=True)
            ws.cell(row=meta_row + i, column=3, value=value)

        wb.save(self.current_file)
        self.workbook = wb

        print(f"📊 Resumen exportado: {self.current_file}")
        return self.current_file

    # ──────────────────────────────────────────────────────────
    # Utilidades
    # ──────────────────────────────────────────────────────────

    @staticmethod
    def _player_label(player, game: Game) -> str:
        repetido = sum(1 for p in game.players if p.name == player.name) > 1
        if repetido:
            return f"{player.name} #{player.player_id + 1}"
        return player.name

    @staticmethod
    def _borde_grueso() -> Border:
        linea = Side(style="medium", color=GRIS_BORDE)
        return Border(left=linea, right=linea, top=linea, bottom=linea)

    @staticmethod
    def _borde_fino() -> Border:
        linea = Side(style="thin", color=GRIS_BORDE)
        return Border(left=linea, right=linea, top=linea, bottom=linea)

    def close(self) -> None:
        if self.workbook:
            self.workbook.close()
            self.workbook = None
