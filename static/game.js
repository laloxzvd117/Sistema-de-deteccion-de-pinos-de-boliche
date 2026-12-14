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
    btnUndo:       document.getElementById('btnUndo'),
    btnRestart:    document.getElementById('btnRestart'),
    btnPause:      document.getElementById('btnPause'),
    countdownOverlay: document.getElementById('countdownOverlay'),
    countdownTitle:   document.getElementById('countdownTitle'),
    countdownPlayer:  document.getElementById('countdownPlayer'),
    countdownNumber:  document.getElementById('countdownNumber'),
    countdownRing:    document.getElementById('countdownRing'),
};

// Segundos de la cuenta regresiva antes de cada tiro. Súbelo a 8 si
// los jugadores necesitan más tiempo para acomodarse en el carril.
const COUNTDOWN_SECONDS = 5;

// Evita que dos cuentas regresivas corran a la vez.
let countdownRunning = false;

// Estado de pausa manual (lo mantiene sincronizado el backend).
let manualPaused = false;

// Traduce los estados del juego que vienen del backend al español
// para mostrarlos en el header.
const GAME_STATUS_LABELS = {
    'NOT_STARTED': 'NO INICIADA',
    'IN_PROGRESS': 'EN CURSO',
    'FINISHED':    'FINALIZADA',
    'PAUSED':      'EN PAUSA',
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
        // Pedir el turno actual para lanzar la primera cuenta regresiva.
        requestInitialTurn();
        // Sincronizar el botón de pausa con el estado real del backend.
        syncPauseState();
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

        case 'turn':
            handleTurn(msg.data);
            break;

        case 'pause_state':
            applyPauseState(msg.data.paused);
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
            const isTenth = i === 9;
            const frame = player.frames[i];
            if (frame) {
                td.innerHTML = buildShotsRow(frame, isTenth);
            } else {
                td.innerHTML = emptyShotsRow(isTenth);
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
            // cumulative puede ser un número o null (bono pendiente).
            if (frame && frame.cumulative !== null && frame.cumulative !== undefined) {
                td.textContent = frame.cumulative;
            } else if (frame && frame.shots.length > 0) {
                // Hay tiros pero el bono aún no se resuelve.
                td.innerHTML = '<span class="frame-partial">—</span>';
            } else {
                td.textContent = '';
            }
            accumRow.appendChild(td);
        }

        tbody.appendChild(accumRow);
    });
}

/**
 * Celdas vacías de un frame sin tiros (2 celdas, 3 en el frame 10).
 */
function emptyShotsRow(isTenth) {
    const n = isTenth ? 3 : 2;
    let cells = '';
    for (let i = 0; i < n; i++) {
        cells += '<span class="frame-shot">&nbsp;</span>';
    }
    return `<div class="frame-shots">${cells}</div>`;
}

/**
 * Convierte los tiros de un frame en sus símbolos oficiales
 * (X, /, número, - para cero). Los pinos se reponen tras strike/spare
 * en el frame 10.
 *
 * Devuelve una lista de objetos {text, cls} para pintar cada celda.
 */
function frameSymbols(frame, isTenth) {
    const out = [];
    const shots = frame.shots || [];

    if (!isTenth) {
        if (shots.length >= 1) {
            const s1 = shots[0].pins;
            if (s1 === 10) {
                out.push({ text: '', cls: '' });
                out.push({ text: 'X', cls: 'strike' });
                return out;
            }
            out.push({ text: s1 === 0 ? '-' : String(s1), cls: '' });
        }
        if (shots.length >= 2) {
            const s2 = shots[1].pins;
            if (shots[0].pins + s2 === 10) {
                out.push({ text: '/', cls: 'spare' });
            } else {
                out.push({ text: s2 === 0 ? '-' : String(s2), cls: '' });
            }
        }
        return out;
    }

    // Frame 10: cada tiro contra los pinos de pie, con reposición.
    let standing = 10;
    for (const shot of shots) {
        const p = shot.pins;
        if (p === 10 && standing === 10) {
            out.push({ text: 'X', cls: 'strike' });
            standing = 10;
        } else if (p === standing) {
            out.push({ text: '/', cls: 'spare' });
            standing = 10;
        } else if (p === 0) {
            out.push({ text: '-', cls: '' });
            standing -= p;
        } else {
            out.push({ text: String(p), cls: '' });
            standing -= p;
            if (standing <= 0) standing = 10;
        }
    }
    return out;
}

/**
 * Construye el HTML de los tiros de un frame (fila superior).
 */
function buildShotsRow(frame, isTenth) {
    const symbols = frameSymbols(frame, isTenth);
    const slots = isTenth ? 3 : 2;

    let cells = '';
    for (let i = 0; i < slots; i++) {
        const sym = symbols[i];
        if (sym) {
            cells += `<span class="frame-shot ${sym.cls}">${sym.text || '&nbsp;'}</span>`;
        } else {
            cells += '<span class="frame-shot">&nbsp;</span>';
        }
    }
    return `<div class="frame-shots">${cells}</div>`;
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
    els.gameStatus.textContent = GAME_STATUS_LABELS[data.status] || data.status || '—';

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
    // Si el usuario pausó manualmente, el badge muestra "EN PAUSA" y no
    // se deja pisar por estados de visión que lleguen rezagados.
    if (manualPaused) return;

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
// Aviso de turno + cuenta regresiva
// ──────────────────────────────────────────────

/**
 * Textos del aviso según el tipo de turno.
 */
function turnTexts(turn) {
    switch (turn.kind) {
        case 'next_player':
            return { title: 'Turno de', player: turn.name };
        case 'next_round':
            return { title: 'Siguiente ronda', player: turn.name };
        case 'next_shot':
            return { title: 'Siguiente tiro', player: turn.name };
        default:
            return null; // finished
    }
}

/**
 * Recibe el evento de turno y lanza la cuenta regresiva 3-2-1-¡Comienza!
 * Al terminar, avisa al backend que reanude la visión.
 */
function handleTurn(turn) {
    if (turn.kind === 'finished') {
        hideCountdown();
        return;
    }
    if (countdownRunning) return;
    const texts = turnTexts(turn);
    if (texts === null) return;
    runCountdown(texts.title, texts.player);
}

function hideCountdown() {
    els.countdownOverlay.classList.add('hidden');
    countdownRunning = false;
}

/**
 * Al cargar la página de juego, pide el turno actual para arrancar
 * la cuenta regresiva del primer tiro (la partida inicia en pausa).
 */
async function requestInitialTurn() {
    try {
        const res = await fetch('/api/turn');
        if (res.ok) handleTurn(await res.json());
    } catch (err) {
        console.error('Error pidiendo turno inicial:', err);
    }
}

/**
 * Pinta un paso de la cuenta y reinicia sus animaciones.
 * step: 3, 2, 1 o 'go'.
 */
function paintCountdownStep(step) {
    const ring = els.countdownRing;
    els.countdownNumber.textContent = step === 'go' ? '¡Comienza!' : step;
    // Hay colores definidos para 3, 2, 1 y go; los números mayores
    // reutilizan el color del 3.
    ring.dataset.step = step === 'go' ? 'go' : String(Math.min(step, 3));

    // Forzar reflow para que las animaciones vuelvan a correr en cada paso.
    ring.classList.remove('ticking');
    void ring.offsetWidth;
    if (step !== 'go') ring.classList.add('ticking');
}

/**
 * Muestra el overlay y corre 3 → 2 → 1 → ¡Comienza! y luego /api/resume.
 */
function runCountdown(title, playerName) {
    countdownRunning = true;
    els.countdownTitle.textContent = title;
    els.countdownPlayer.textContent = playerName;
    els.countdownOverlay.classList.remove('hidden');

    let n = COUNTDOWN_SECONDS;
    paintCountdownStep(n);

    const tick = setInterval(() => {
        n -= 1;
        if (n > 0) {
            paintCountdownStep(n);
        } else if (n === 0) {
            paintCountdownStep('go');
        } else {
            clearInterval(tick);
            hideCountdown();
            resumeVision();
        }
    }, 1000);
}

/**
 * Pide al backend reanudar el conteo de visión tras la cuenta regresiva.
 */
async function resumeVision() {
    try {
        await fetch('/api/resume', { method: 'POST' });
    } catch (err) {
        console.error('Error al reanudar visión:', err);
    }
}

/**
 * Rehace el último tiro: pide confirmación suave y llama a /api/undo.
 * El backend borra el tiro del marcador y devuelve el turno al jugador.
 */
async function undoLastShot() {
    const ok = confirm('¿Rehacer el último tiro? El tiro se borrará y el jugador tira de nuevo.');
    if (!ok) return;

    const btn = els.btnUndo;
    if (btn) {
        btn.disabled = true;
        btn.textContent = '⏳ Rehaciendo...';
    }

    try {
        const res = await fetch('/api/undo', { method: 'POST' });
        const data = await res.json();
        if (!res.ok) {
            throw new Error(data.detail || 'No se pudo rehacer el tiro');
        }
        // El scoreboard y el turno llegan por WebSocket automáticamente.
        resetManual();
    } catch (err) {
        alert(`❌ ${err.message}`);
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.textContent = '↩️ Rehacer último tiro';
        }
    }
}

/**
 * Alterna la pausa manual del conteo de visión.
 * Es un corte seco: pausa/reanuda sin cuenta regresiva.
 */
async function togglePause() {
    const btn = els.btnPause;
    if (btn) btn.disabled = true;
    try {
        const res = await fetch('/api/toggle-pause', { method: 'POST' });
        const data = await res.json();
        if (!res.ok) {
            throw new Error(data.detail || 'No se pudo cambiar la pausa');
        }
        // El estado real llega por WebSocket (pause_state), pero lo
        // aplicamos también aquí por si el broadcast tarda.
        applyPauseState(data.paused);
    } catch (err) {
        alert(`❌ ${err.message}`);
    } finally {
        if (btn) btn.disabled = false;
    }
}

/**
 * Refleja el estado de pausa en el botón y el badge de visión.
 */
function applyPauseState(paused) {
    manualPaused = paused;
    const btn = els.btnPause;
    if (btn) {
        btn.textContent = paused ? '▶️ Reanudar' : '⏸️ Pausar';
        btn.classList.toggle('btn-resume', paused);
    }
    if (paused) {
        stopSettleTimer();
        els.visionState.textContent = '⏸ EN PAUSA';
        els.visionState.className = 'vision-badge vision-PAUSED';
    }
}

/**
 * Consulta el estado de pausa al cargar para sincronizar el botón.
 */
async function syncPauseState() {
    try {
        const res = await fetch('/api/vision-status');
        if (res.ok) {
            const data = await res.json();
            applyPauseState(data.paused);
        }
    } catch (err) {
        console.error('Error consultando estado de visión:', err);
    }
}

/**
 * Reinicia la partida completa, con confirmación.
 */
async function restartGame() {
    const ok = confirm('¿Seguro? Se borrará el marcador y la partida actual.');
    if (!ok) return;
    try {
        await fetch('/api/reset', { method: 'POST' });
        // Tras reiniciar, volver al inicio para armar una partida nueva.
        window.location.href = '/setup';
    } catch (err) {
        alert(`❌ Error al reiniciar: ${err.message}`);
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
window.undoLastShot = undoLastShot;
window.restartGame = restartGame;
window.togglePause = togglePause;

// Iniciar conexión al cargar la página
document.addEventListener('DOMContentLoaded', () => {
    console.log('🎳 Iniciando Bowling Monitor...');
    connectWebSocket();
});
