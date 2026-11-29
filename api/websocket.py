"""
Gestor de WebSockets para el sistema de monitoreo de boliche.

Maneja conexiones persistentes con los clientes del frontend:
    - Al conectar: envía el scoreboard completo
    - Durante el juego: broadcast de actualizaciones
    - Maneja desconexiones sin romper el servidor

Endpoint: WS /ws
"""

import json
from typing import Dict, List, Optional, Set

from fastapi import APIRouter, WebSocket, WebSocketDisconnect


router: APIRouter = APIRouter()


class ConnectionManager:
    """
    Gestor de conexiones WebSocket activas.

    Mantiene un set de conexiones activas y proporciona
    métodos para enviar mensajes individuales o broadcast.

    Attributes:
        active_connections (Set[WebSocket]): Conexiones activas.
    """

    def __init__(self) -> None:
        self.active_connections: Set[WebSocket] = set()

    # ──────────────────────────────────────────────────────────
    # Ciclo de conexión
    # ──────────────────────────────────────────────────────────

    async def connect(self, websocket: WebSocket) -> None:
        """
        Acepta y registra una nueva conexión WebSocket.

        Args:
            websocket: Conexión WebSocket del cliente.
        """
        await websocket.accept()
        self.active_connections.add(websocket)
        print(f"🔌 Cliente WS conectado. Total: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket) -> None:
        """
        Elimina una conexión del registro.

        Args:
            websocket: Conexión WebSocket a eliminar.
        """
        self.active_connections.discard(websocket)
        print(f"🔌 Cliente WS desconectado. Total: {len(self.active_connections)}")

    # ──────────────────────────────────────────────────────────
    # Envío de mensajes
    # ──────────────────────────────────────────────────────────

    async def send_json(self, websocket: WebSocket, data: Dict) -> None:
        """
        Envía un mensaje JSON a un cliente específico.

        Args:
            websocket: Conexión destino.
            data: Dict a serializar como JSON.
        """
        try:
            await websocket.send_text(json.dumps(data))
        except Exception as e:
            print(f"⚠️  Error enviando a cliente: {e}")
            self.disconnect(websocket)

    async def broadcast_json(self, data: Dict) -> None:
        """
        Envía un mensaje JSON a todos los clientes conectados.

        Args:
            data: Dict a serializar y broadcastear.
        """
        if not self.active_connections:
            return

        message = json.dumps(data)
        disconnected: List[WebSocket] = []

        for connection in self.active_connections:
            try:
                await connection.send_text(message)
            except Exception as e:
                print(f"⚠️  Error en broadcast: {e}")
                disconnected.append(connection)

        # Limpiar conexiones rotas
        for conn in disconnected:
            self.disconnect(conn)

    # ──────────────────────────────────────────────────────────
    # Utilidades
    # ──────────────────────────────────────────────────────────

    @property
    def connection_count(self) -> int:
        """Número de conexiones activas."""
        return len(self.active_connections)


# Instancia singleton del gestor
manager: ConnectionManager = ConnectionManager()


# ──────────────────────────────────────────────────────────
# Endpoint WebSocket
# ──────────────────────────────────────────────────────────

@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    """
    Endpoint WebSocket principal.

    Al conectar, envía el scoreboard actual.
    Luego escucha mensajes del cliente (ping, comandos).
    """
    await manager.connect(websocket)

    try:
        # Enviar scoreboard inicial
        from api.routes import game_logic
        scoreboard = game_logic.get_scoreboard()

        await manager.send_json(websocket, {
            "type": "scoreboard",
            "data": scoreboard,
        })

        # Loop de escucha
        while True:
            try:
                # Esperar mensaje del cliente (con timeout)
                data = await websocket.receive_text()

                try:
                    message = json.loads(data)
                    msg_type = message.get("type", "unknown")

                    if msg_type == "ping":
                        await manager.send_json(websocket, {
                            "type": "pong",
                            "timestamp": message.get("timestamp"),
                        })

                    elif msg_type == "get_scoreboard":
                        scoreboard = game_logic.get_scoreboard()
                        await manager.send_json(websocket, {
                            "type": "scoreboard",
                            "data": scoreboard,
                        })

                    else:
                        await manager.send_json(websocket, {
                            "type": "error",
                            "message": f"Tipo de mensaje desconocido: {msg_type}",
                        })

                except json.JSONDecodeError:
                    await manager.send_json(websocket, {
                        "type": "error",
                        "message": "JSON inválido",
                    })

            except WebSocketDisconnect:
                break

    except WebSocketDisconnect:
        pass
    except Exception as e:
        print(f"⚠️  Error en WebSocket: {e}")
    finally:
        manager.disconnect(websocket)