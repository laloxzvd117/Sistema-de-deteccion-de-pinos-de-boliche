"""
Rutas REST de la API del sistema de monitoreo de boliche.

Endpoints:
    GET  /              → redirige a /setup
    GET  /setup         → sirve setup.html
    GET  /game          → sirve juego.html
    GET  /results       → sirve resultados.html
    POST /api/start     → inicia partida
    POST /api/shot      → registra tiro manual (corrección)
    POST /api/export    → exporta Excel
    GET  /video/cam0    → MJPEG cámara (pinos, con overlay del pipeline)
"""

import asyncio
from pathlib import Path
from typing import AsyncGenerator, Dict, List, Optional, Union

import cv2
import numpy as np
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field

from game.logic import GameLogic
from storage.excel_writer import ExcelWriter
from vision.camera import CameraStream, find_usb_cameras
from vision.detector import BowlingDetector
from vision.pipeline import VisionPipeline

EXPORTS_DIR: Path = Path(__file__).resolve().parent.parent / "exports"

router: APIRouter = APIRouter()

game_logic: GameLogic = GameLogic()
excel_writer: ExcelWriter = ExcelWriter(exports_dir=str(EXPORTS_DIR))

camera: Optional[CameraStream] = None
detector: Optional[BowlingDetector] = None
vision_pipeline: Optional[VisionPipeline] = None

_event_loop: Optional[asyncio.AbstractEventLoop] = None


def init_vision_system(cam: CameraStream, det: BowlingDetector) -> None:
    """Inyecta las instancias de visión y crea el pipeline."""
    global camera, detector, vision_pipeline
    camera = cam
    detector = det
    vision_pipeline = VisionPipeline(
        camera=cam,
        detector=det,
        game_logic=game_logic,
        excel_writer=excel_writer,
        on_shot=_on_shot_callback,
        on_turn=_on_turn_callback,
    )


def start_vision_system() -> None:
    """Arranca el pipeline."""
    global _event_loop
    if vision_pipeline is None:
        return
    _event_loop = asyncio.get_running_loop()
    vision_pipeline.start()


def stop_vision_system() -> None:
    """Detiene el pipeline de visión."""
    if vision_pipeline is not None:
        vision_pipeline.stop()


def _on_shot_callback(scoreboard: Dict) -> None:
    """Envía el marcador por WebSocket desde el hilo del pipeline."""
    if _event_loop is None or _event_loop.is_closed():
        return
    asyncio.run_coroutine_threadsafe(
        _broadcast_scoreboard(scoreboard),
        _event_loop,
    )


def _on_turn_callback(turn: Dict) -> None:
    """Envía el aviso de próximo turno (cuenta regresiva) desde el pipeline."""
    if _event_loop is None or _event_loop.is_closed():
        return
    asyncio.run_coroutine_threadsafe(
        _broadcast_turn(turn),
        _event_loop,
    )


class StartGameRequest(BaseModel):
    team: str = Field(..., min_length=1, max_length=50)
    players: List[str] = Field(..., min_length=1, max_length=4)
    camera_source: Optional[str] = Field(
        default=None,
        description=(
            "Fuente de video. Si es un número ('0', '2') se usa como índice USB; "
            "si es una URL ('http://...') se usa como cámara IP. "
            "Si se omite, se mantiene la cámara actual."
        ),
    )


class ShotRequest(BaseModel):
    knocked: int = Field(..., ge=0, le=10)


# ── Páginas HTML ──────────────────────────────────────────────

@router.get("/")
async def root() -> RedirectResponse:
    return RedirectResponse(url="/setup")


@router.get("/setup", response_class=HTMLResponse)
async def setup_page(request: Request) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(
        "setup.html", {"request": request},
    )


@router.get("/game", response_class=HTMLResponse)
async def game_page(request: Request) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(
        "juego.html", {"request": request},
    )


@router.get("/results", response_class=HTMLResponse)
async def results_page(request: Request) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(
        "resultados.html", {"request": request},
    )


# ── API REST ──────────────────────────────────────────────────

@router.get("/api/cameras")
async def list_cameras() -> dict:
    """
    Detecta cámaras USB disponibles y sugiere cuál usar.

    El sugerido es el de mayor índice (suele ser la cámara USB externa,
    no la webcam integrada).
    """
    current: Optional[str] = None
    if camera is not None:
        current = str(camera.camera_index)

    detected: List[int] = find_usb_cameras()
    suggested: Optional[int] = max(detected) if detected else None

    return {
        "detected": detected,
        "suggested": suggested,
        "current": current,
    }


def _swap_camera(source: str) -> None:
    """Detiene la cámara actual y abre una nueva con la fuente dada."""
    global camera
    if camera is None or vision_pipeline is None:
        return

    # Parsear: si es dígito, índice USB; si no, URL.
    new_source: Union[int, str] = int(source) if source.lstrip("-").isdigit() else source

    # Si ya es la misma fuente, no hacemos nada.
    if new_source == camera.camera_index:
        return

    width, height, fps, rotate = camera.width, camera.height, camera.fps, camera.rotate
    camera.stop()
    camera = CameraStream(
        camera_index=new_source,
        width=width,
        height=height,
        fps=fps,
        rotate=rotate,
    )
    camera.start()
    vision_pipeline.camera = camera


@router.post("/api/start")
async def start_game(body: StartGameRequest) -> dict:
    try:
        # Si el usuario eligió otra cámara en el setup, la cambiamos.
        if body.camera_source is not None:
            _swap_camera(body.camera_source)

        game = game_logic.new_game(team=body.team, players=body.players)
        excel_writer.start_game_file(game)
        # La partida arranca con la visión en pausa; el frontend mostrará
        # la cuenta regresiva del primer tiro y luego llamará a /api/resume.
        if vision_pipeline is not None:
            vision_pipeline.pause()
        return {
            "game_id": game.game_id,
            "status": game.status.name,
            "redirect": "/game",
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/api/turn")
async def current_turn() -> dict:
    """Turno actual, para que el frontend pida la primera cuenta regresiva."""
    return _current_turn_event()


@router.post("/api/resume")
async def resume_vision() -> dict:
    """El frontend llama aquí al terminar la cuenta regresiva (¡Comienza!)."""
    if vision_pipeline is None:
        raise HTTPException(status_code=409, detail="Visión no inicializada")
    vision_pipeline.resume()
    return {"status": "resumed", "paused": vision_pipeline.is_paused}


@router.get("/api/vision-status")
async def vision_status() -> dict:
    """Estado de la visión (pausada o activa), para sincronizar el botón."""
    if vision_pipeline is None:
        return {"paused": True, "available": False}
    return {"paused": vision_pipeline.is_paused, "available": True}


@router.post("/api/pause")
async def pause_vision() -> dict:
    """Pausa manual del conteo de visión (botón de pausa en la UI)."""
    if vision_pipeline is None:
        raise HTTPException(status_code=409, detail="Visión no inicializada")
    vision_pipeline.pause()
    await _broadcast_pause_state(True)
    return {"status": "paused", "paused": True}


@router.post("/api/toggle-pause")
async def toggle_pause() -> dict:
    """
    Alterna el estado de pausa manual.

    Pausar es un corte seco (no dispara cuenta regresiva). Reanudar
    manualmente tampoco: retoma el conteo de inmediato.
    """
    if vision_pipeline is None:
        raise HTTPException(status_code=409, detail="Visión no inicializada")

    if vision_pipeline.is_paused:
        vision_pipeline.resume()
    else:
        vision_pipeline.pause()

    paused = vision_pipeline.is_paused
    await _broadcast_pause_state(paused)
    return {"status": "toggled", "paused": paused}


@router.post("/api/undo")
async def undo_last_shot() -> dict:
    """
    Rehace el último tiro: lo borra del marcador y devuelve el turno
    al jugador que lo realizó, para que pueda tirar otra vez.
    """
    try:
        removed = game_logic.undo_last_shot()
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))

    game = game_logic.current_game

    # Reflejar el undo en el Excel
    excel_writer.undo_shot(
        game=game,
        player_id=removed["player_id"],
        frame_number=removed["frame"],
        shot_number=removed["shot"],
        pins=removed["pins"],
    )

    scoreboard = game_logic.get_scoreboard()
    await _broadcast_scoreboard(scoreboard)

    # Pausar la visión y lanzar la cuenta regresiva del tiro repetido.
    if vision_pipeline is not None:
        vision_pipeline.pause()
        vision_pipeline.state_machine.reset()
        turn = {
            "kind": "next_shot",
            "player_id": removed["player_id"],
            "name": removed["name"],
            "frame": removed["frame"],
            "shot": removed["shot"],
        }
        await _broadcast_turn(turn)

    return {"status": "undone", "removed": removed}


@router.post("/api/reset")
async def reset_game() -> dict:
    """Reinicia la partida: borra el marcador y detiene el conteo."""
    if vision_pipeline is not None:
        vision_pipeline.pause()
        vision_pipeline.state_machine.reset()
    game_logic.reset()
    await _broadcast_scoreboard(game_logic.get_scoreboard())
    return {"status": "reset"}


@router.post("/api/shot")
async def register_shot(body: ShotRequest) -> dict:
    try:
        if game_logic.current_game is None:
            raise RuntimeError("No hay partida activa.")

        player_before = game_logic.current_game.current_player
        if player_before is None:
            raise RuntimeError("No hay jugador activo.")

        frame_before = player_before.current_frame
        frame_number = (
            frame_before.frame_number
            if frame_before
            else len(player_before.frames) + 1
        )
        shot_number = (
            frame_before.current_shot_number
            if frame_before
            else 1
        )

        before = {
            "player_id": player_before.player_id,
            "name": player_before.name,
            "frame": frame_number,
            "shot": shot_number,
        }

        game = game_logic.register_shot(knocked=body.knocked)

        excel_writer.write_shot(
            game=game,
            player_name=player_before.name,
            player_id=player_before.player_id,
            frame_number=frame_number,
            shot_number=shot_number,
            knocked=body.knocked,
        )

        scoreboard = game_logic.get_scoreboard()
        await _broadcast_scoreboard(scoreboard)

        # Mismo flujo que un tiro por visión: pausar y avisar el próximo turno.
        if vision_pipeline is not None:
            vision_pipeline.pause()
            await _broadcast_turn(vision_pipeline._build_turn_event(before, game))

        return scoreboard

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/api/export")
async def export_excel() -> dict:
    game = game_logic.get_current_game()
    if game is None:
        raise HTTPException(status_code=404, detail="No hay partida activa")

    filepath = excel_writer.export_summary(game)

    return {
        "download_url": f"/exports/{filepath.name}",
        "filename": filepath.name,
        "status": "exported",
    }


# ── Video streaming MJPEG ─────────────────────────────────────

@router.get("/video/cam0")
async def video_cam0() -> StreamingResponse:
    """Stream MJPEG de la cámara (pinos + detección)."""
    return StreamingResponse(
        _generate_frames(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


def _get_display_frame() -> np.ndarray:
    """Frame más reciente de la cámara con las últimas detecciones encima."""
    if camera is not None:
        raw = camera.get_frame()
        if raw is not None:
            if vision_pipeline is not None:
                return vision_pipeline.render_frame(raw)
            return raw

    return _create_error_frame("Sin senal - Camara no inicializada")


async def _generate_frames() -> AsyncGenerator[bytes, None]:
    """Generador asíncrono de frames MJPEG."""
    while True:
        frame = _get_display_frame()

        ret, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 60])
        if ret:
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + buffer.tobytes() + b"\r\n"
            )

        await asyncio.sleep(1 / 25)


def _create_error_frame(message: str) -> np.ndarray:
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    cv2.putText(
        frame, message, (50, 240),
        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2,
    )
    return frame


# ── Utilidades ────────────────────────────────────────────────

async def _broadcast_scoreboard(scoreboard: dict) -> None:
    try:
        from api.websocket import manager
        await manager.broadcast_json({
            "type": "scoreboard",
            "data": scoreboard,
        })
    except Exception as e:
        print(f"Error en broadcast: {e}")


async def _broadcast_turn(turn: dict) -> None:
    try:
        from api.websocket import manager
        await manager.broadcast_json({
            "type": "turn",
            "data": turn,
        })
    except Exception as e:
        print(f"Error en broadcast de turno: {e}")


async def _broadcast_pause_state(paused: bool) -> None:
    """Avisa a todas las pestañas si la visión quedó pausada o activa."""
    try:
        from api.websocket import manager
        await manager.broadcast_json({
            "type": "pause_state",
            "data": {"paused": paused},
        })
    except Exception as e:
        print(f"Error en broadcast de pausa: {e}")


def _current_turn_event() -> dict:
    """Describe el turno actual para el aviso inicial de cuenta regresiva."""
    game = game_logic.current_game
    if game is None or game.is_finished or game.current_player is None:
        return {"kind": "finished"}
    player = game.current_player
    return {
        "kind": "next_player",
        "player_id": player.player_id,
        "name": player.name,
        "frame": game.current_frame_number,
        "shot": game.current_shot_number,
    }
