/**
 * game.js - Lógica del frontend para la página de juego en vivo.
 *
 * Responsabilidades:
 *  - Conectar/desconectar WebSocket con reconexión automática
 *  - Actualizar el marcador (scoreboard) en tiempo real
 *  - Mostrar jugador/frame/tiro actual
 *  - Manejar botones de corrección manual
 *  - Actualizar indicador de estado de visión
 */

// ──────────────────────────────────────────────
// Estado global del frontend
// ──────────────────────────────────────────────
let ws = null;
let wsReconnectDelay = 1000; // ms
let wsMaxReconnectDelay = 30000;
let manualPins = 0; // Valor ajustado manualmente
let currentScoreboard = null;

// ──────────────────────────────────────────────
// Referencias DOM
// ──────────────────────────────────────────────
const els = {
    teamName:      document.getElementById('teamName'),
    gameStatus:    document.getElementById('gameStatus'),
    currentPlayer: document.getElementById('currentPlayer'),
    currentFrame:  document.getElementById('currentFrame'),
    currentShot:   document.getElementById('currentShot'),
    visionState:   document.getElementById('visionState'),
    scoreboardBody: document.getElementById('scoreboardBody'),
    manualCount:   document.getElementById('manualCount'),
    wsStatus:      document.getElementById('wsStatus'),
    btnMinus:      document.getElementById('btnMinus'),
    btnPlus:       document.getElementById('btnPlus'),
    btnConfirm:    document.getElementById('btnConfirm'),
    btnReset:      document.getElementById('btnReset'),
};

// ──────────────────────────────────────────────
// WebSocket
// ──────────────────────────────────────────────

/**
 * Inicia la conexión WebSocket con reconexión automática.
 */
function connectWebSocket() {
    updateWsStatus('connecting', '🔄 Conectando...');

    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const url = `${protocol}//${location.host}/ws`;

    ws = new WebSocket(url);

    ws.onopen = () => {
        console.log('✅ WebSocket conectado');
        updateWsStatus('connected', '✅ En vivo');
        wsReconnectDelay = 1000; // Reset delay

        // Solicitar scoreboard inicial
        ws.send(JSON.stringify({ type: 'get_scoreboard' }));
    };

    ws.onmessage = (event) => {
        try {
            const msg = JSON.parse(event.data);
            handleWsMessage(msg);
        } catch (e) {
            console.error('Error parseando mensaje WS:', e);
        }
    };

    ws.onclose = () => {
        console.log('⚠️ WebSocket desconectado');
        updateWsStatus('disconnected', '❌ Desconectado');
        scheduleReconnect();
    };

    ws.onerror = (err) => {
        console.error('Error WebSocket:', err);
        ws.close();
    };
}

/**
 * Programa la reconexión con backoff exponencial.
 */
function scheduleReconnect() {
    console.log(`🔄 Reconectando en ${wsReconnectDelay / 1000}s...`);
    setTimeout(() => {
        wsReconnectDelay = Math.min(wsReconnectDelay * 2, wsMaxReconnectDelay);
        connectWebSocket();
    }, wsReconnectDelay);
}

/**
 * Maneja los mensajes recibidos por WebSocket.
 */
function handleWsMessage(msg) {
    switch (msg.type) {
        case 'scoreboard':
            currentScoreboard = msg.data;
            updateScoreboard(msg.data);
            updateStatus(msg.data);
            break;

        case 'vision_state':
            updateVisionState(msg.data.state, msg.data);
            break;

        case 'pong':
            // Heartbeat, no action needed
            break;

        case 'error':
            console.error('Error del servidor:', msg.message);
            break;

        default:
            console.warn('Tipo de mensaje desconocido:', msg.type);
    }
}

/**
 * Envía un mensaje ping al servidor.
 */
function sendPing() {
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({
            type: 'ping',
            timestamp: Date.now(),
        }));
    }
}

// Ping cada 30 segundos para mantener la conexión viva
setInterval(sendPing, 30000);

// ──────────────────────────────────────────────
// Actualización del Scoreboard
// ──────────────────────────────────────────────

/**
 * Actualiza la tabla de puntajes con los datos recibidos.
 */
function updateScoreboard(data) {
    if (!data || data.status === 'no_game') {
        els.scoreboardBody.innerHTML = `
            <tr>
                <td colspan="12" style="text-align:center; padding: 2rem; color: var(--text-muted);">
                    No hay partida activa. Ve a <a href="/setup">Setup</a> para iniciar.
                </td>
            </tr>`;
        return;
    }

    const tbody = els.scoreboardBody;
    tbody.innerHTML = '';

    data.players.forEach((player) => {
        // --- FILA 1: Nombre + tiros individuales por frame ---
        const shotsRow = document.createElement('tr');
        if (player.is_current) shotsRow.classList.add('current-player');

        const nameCell = document.createElement('td');
        nameCell.className = 'col-player';
        nameCell.rowSpan = 2;
        nameCell.textContent = player.name;
        shotsRow.appendChild(nameCell);

        for (let i = 0; i < 10; i++) {
            const td = document.createElement('td');
            td.className = 'frame-shots-cell';
            const frame = player.frames[i];
            if (frame) {
                td.innerHTML = buildShotsRow(frame);
            } else {
                td.innerHTML = `<div class="frame-shots">
                    <span class="frame-shot">&nbsp;</span>
                    <span class="frame-shot">&nbsp;</span>
                </div>`;
            }
            shotsRow.appendChild(td);
        }

        // Total (rowspan 2)
        const totalCell = document.createElement('td');
        totalCell.className = 'col-total';
        totalCell.rowSpan = 2;
        totalCell.textContent = player.total_score;
        shotsRow.appendChild(totalCell);

        tbody.appendChild(shotsRow);

        // --- FILA 2: Acumulado progresivo por frame ---
        const accumRow = document.createElement('tr');
        if (player.is_current) accumRow.classList.add('current-player');
        accumRow.classList.add('accum-row');

        for (let i = 0; i < 10; i++) {
            const td = document.createElement('td');
            td.className = 'frame-accum-cell';
            const frame = player.frames[i];
            if (frame && frame.is_complete) {
                td.textContent = frame.cumulative;
            } else if (frame && frame.shots.length > 0) {
                td.innerHTML = `<span class="frame-partial">${frame.cumulative}</span>`;
            } else {
                td.textContent = '';
            }
            accumRow.appendChild(td);
        }

        tbody.appendChild(accumRow);
    });
}

/**
 * Construye el HTML de los tiros de un frame (fila superior).
 */
function buildShotsRow(frame) {
    if (frame.is_strike) {
        return `<div class="frame-shots">
            <span class="frame-shot">&nbsp;</span>
            <span class="frame-shot strike">X</span>
        </div>`;
    }

    const s1 = frame.shots[0] ? (frame.shots[0].pins === 0 ? '—' : frame.shots[0].pins) : '';
    const s2 = frame.shots[1] !== undefined
        ? (frame.is_spare ? '/' : (frame.shots[1].pins === 0 ? '—' : frame.shots[1].pins))
        : '';

    return `<div class="frame-shots">
        <span class="frame-shot">${s1}</span>
        <span class="frame-shot ${frame.is_spare ? 'spare' : ''}">${s2}</span>
    </div>`;
}

// ──────────────────────────────────────────────
// Actualización del estado actual
// ──────────────────────────────────────────────

/**
 * Actualiza el header con jugador/frame/tiro actual.
 */
function updateStatus(data) {
    if (!data || data.status === 'no_game') {
        els.teamName.textContent = '—';
        els.gameStatus.textContent = 'SIN PARTIDA';
        els.currentPlayer.textContent = '—';
        els.currentFrame.textContent = '—';
        els.currentShot.textContent = '—';
        return;
    }

    els.teamName.textContent = data.team_name || '—';
    els.gameStatus.textContent = data.status || '—';

    if (data.current_player) {
        els.currentPlayer.textContent = data.current_player.name;
    } else {
        els.currentPlayer.textContent = '—';
    }

    els.currentFrame.textContent = data.current_frame || '—';
    els.currentShot.textContent = data.current_shot || '—';

    // Si la partida terminó, mostrar mensaje
    if (data.is_finished) {
        els.gameStatus.textContent = '🏁 FINALIZADA';
    }
}

/**
 * Actualiza el indicador de estado de visión.
 */
let settleTimer = null;

function stopSettleTimer() {
    if (settleTimer !== null) {
        clearInterval(settleTimer);
        settleTimer = null;
    }
}

function renderSettleLabel(startedAt, minSeconds) {
    const elapsed = (Date.now() - startedAt) / 1000;
    els.visionState.textContent = elapsed < minSeconds
        ? `ESTABILIZANDO ${Math.floor(elapsed)}/${minSeconds} s`
        : 'ESTABILIZANDO · CONFIRMANDO';
}

function updateVisionState(state, info = {}) {
    const stateLabels = {
        'WAITING':          'ESPERANDO',
        'BALL_DETECTED':    'BOLA DETECTADA',
        'SETTLING':         'ESTABILIZANDO',
        'SHOT_REGISTERED':  'TIRO REGISTRADO',
    };
    const validStates = Object.keys(stateLabels);
    const internalState = validStates.includes(state) ? state : 'WAITING';

    stopSettleTimer();
    els.visionState.textContent = stateLabels[internalState];
    els.visionState.className = `vision-badge vision-${internalState}`;

    if (internalState === 'SETTLING' && info.settle_min) {
        const startedAt = Date.now() - (info.settle_elapsed || 0) * 1000;
        renderSettleLabel(startedAt, info.settle_min);
        settleTimer = setInterval(
            () => renderSettleLabel(startedAt, info.settle_min), 250);
    }
}

// ──────────────────────────────────────────────
// Corrección manual
// ──────────────────────────────────────────────

/**
 * Ajusta el contador manual de pinos.
 */
function adjustPins(delta) {
    manualPins = Math.max(0, Math.min(10, manualPins + delta));
    els.manualCount.textContent = manualPins;
}

/**
 * Resetea el contador manual.
 */
function resetManual() {
    manualPins = 0;
    els.manualCount.textContent = '0';
}

/**
 * Confirma el tiro manual y lo envía al servidor.
 */
async function confirmShot() {
    if (manualPins < 0 || manualPins > 10) {
        alert('⚠️ El número de pinos debe estar entre 0 y 10.');
        return;
    }

    els.btnConfirm.disabled = true;
    els.btnConfirm.textContent = '⏳ Enviando...';

    try {
        const response = await fetch('/api/shot', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ knocked: manualPins }),
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.detail || 'Error al registrar el tiro');
        }

        // El scoreboard se actualizará por WebSocket broadcast
        resetManual();

    } catch (err) {
        alert(`❌ Error: ${err.message}`);
    } finally {
        els.btnConfirm.disabled = false;
        els.btnConfirm.textContent = '✅ Confirmar Tiro';
    }
}

// ──────────────────────────────────────────────
// Utilidades
// ──────────────────────────────────────────────

/**
 * Actualiza el indicador visual del estado WebSocket.
 */
function updateWsStatus(state, text) {
    els.wsStatus.textContent = text;
    els.wsStatus.className = `ws-status ws-${state}`;
}

// ──────────────────────────────────────────────
// Inicialización
// ──────────────────────────────────────────────

// Exponer funciones al scope global (usadas por onclick en HTML)
window.adjustPins = adjustPins;
window.resetManual = resetManual;
window.confirmShot = confirmShot;

// Iniciar conexión al cargar la página
document.addEventListener('DOMContentLoaded', () => {
    console.log('🎳 Iniciando Bowling Monitor...');
    connectWebSocket();
});
