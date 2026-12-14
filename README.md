# Sistema de detección de pinos

Sistema de visión por computadora para detectar y contar pinos de boliche en tiempo real, con marcador oficial (puntaje máximo 300). Utiliza una cámara USB, un modelo YOLOv8 exportado a ONNX y un backend FastAPI con WebSocket para transmitir el estado del juego al navegador. Soporta **2 carriles simultáneos** en una sola computadora.

---

## Características

- **Detección en tiempo real** de pinos de pie con modelo ONNX (exportado desde YOLOv8 nano fine-tuneado)
- **Preprocesamiento CLAHE** para mejorar detección en condiciones de iluminación variable
- **Validación de pinos (PinValidator)** con tracking IoU para evitar falsos positivos
- **Máquina de estados** de tiro: `ESPERANDO → BOLA DETECTADA → ESTABILIZANDO → TIRO REGISTRADO`
- **Puntaje oficial de boliche** con chuza, spare y bonos (máximo 300 puntos)
- **Soporte multi-carril**: 2 cámaras/carriles en la misma PC, cada uno en su pestaña
- **Transmisión en vivo** por WebSocket al frontend
- **Exportación automática** a Excel (`.xlsx`) del historial de cada partida
- **Corrección manual** de pinos desde la interfaz web
- **Pausa y deshacer** desde la interfaz
- **Cuenta regresiva entre tiros** con aviso del jugador o de la ronda
- **Cooldown de 10 s** entre tiros para evitar registros dobles
- **Empaquetable como .exe** con PyInstaller (~300-400 MB)

---

## Stack tecnológico

| Componente | Tecnología |
|---|---|
| Backend | FastAPI, Uvicorn |
| Visión | OpenCV (headless), ONNX Runtime |
| Modelo | YOLOv8 nano fine-tuneado con dataset propio (Roboflow), exportado a ONNX |
| Frontend | HTML + CSS + JavaScript vanilla, WebSocket |
| Almacenamiento | openpyxl (archivos `.xlsx`) |
| Empaquetado | PyInstaller |

---

## Requisitos

- Python 3.10 o superior
- Windows (para .exe) / Linux / macOS
- Cámara USB (o IP como alternativa)
- ~400 MB de espacio libre

---

## Instalación

### 1. Clonar el repositorio

```bash
git clone https://github.com/laloxzvd117/Sistema-de-detecci-n-de-pinos-de-boliche.git
cd Sistema-de-detecci-n-de-pinos-de-boliche
```

### 2. Crear entorno virtual

```bash
python -m venv venv
source venv/bin/activate      # Linux / macOS
# venv\Scripts\activate       # Windows
```

### 3. Instalar dependencias

```bash
pip install -r requirements.txt
```

### 4. Exportar el modelo a ONNX

Si solo tienes `models/boliche.pt`, necesitas convertirlo a ONNX (requiere `ultralytics` instalado solo para este paso):

```bash
pip install ultralytics
python export_onnx.py
```

Esto genera `models/boliche.onnx`. Después puedes desinstalar ultralytics si quieres ahorrar espacio.

---

## Uso

### Un solo carril

```bash
python main.py --port 8000 --lane 1
```

Abre `http://localhost:8000` en el navegador.

### Dos carriles simultáneos

En Windows, ejecuta:

```
lanzar_carriles.bat
```

Esto abre 2 procesos independientes:
- **Carril 1**: `http://localhost:8000`
- **Carril 2**: `http://localhost:8001`

Abre cada URL en una pestaña del navegador y divide la pantalla.

### Flujo de juego

1. Abre `http://localhost:8000/setup`
2. Ingresa nombre del equipo y los jugadores (1 a 4)
3. Haz clic en **Iniciar partida**
4. La vista de juego muestra:
   - Cámara con detecciones superpuestas
   - Estado de visión en vivo
   - Marcador con tiros y puntaje acumulado (oficial, máx. 300)
   - Corrección manual, pausa y deshacer
5. Al finalizar, los resultados se exportan a `exports/<equipo>_<fecha>.xlsx`

---

## Compilar como .exe (Windows)

### Requisitos previos

- Tener `models/boliche.onnx` generado (ver paso 4 de instalación)
- Windows 10/11

### Compilar

Ejecuta `build.bat` o manualmente:

```bash
pip install pyinstaller
pyinstaller boliche.spec --noconfirm --clean
```

El ejecutable queda en `dist/BolicheCDV/BolicheCDV.exe`.

### Ejecutar el .exe con 2 carriles

Copia `lanzar_carriles_exe.bat` dentro de `dist/BolicheCDV/` y ejecútalo desde ahí.

---

## Estructura del proyecto

```
Sistema-de-deteccion-de-pinos-de-boliche/
├── api/
│   ├── routes.py              # Endpoints REST
│   └── websocket.py           # Canal WebSocket para el marcador en vivo
├── game/
│   ├── logic.py               # Reglas oficiales del juego (frames, bonos, turnos)
│   └── models.py              # Dataclasses: Shot, Frame, Player, Game
├── vision/
│   ├── camera.py              # Captura de video de la cámara USB
│   ├── detector.py            # Detector original con Ultralytics (fallback)
│   ├── detector_onnx.py       # Detector ONNX Runtime (producción)
│   ├── shot_state.py          # Máquina de estados del ciclo del tiro
│   └── pipeline.py            # Orquesta cámara + detector + lógica
├── storage/
│   └── excel_writer.py        # Exporta partidas a archivos .xlsx
├── static/
│   ├── game.js                # Lógica del frontend y WebSocket
│   └── style.css              # Estilos del marcador (paleta CDV)
├── templates/
│   ├── setup.html             # Pantalla de configuración de partida
│   ├── juego.html             # Pantalla principal con cámara y marcador
│   └── resultados.html        # Pantalla de resultados finales
├── models/
│   ├── boliche.pt             # Modelo YOLOv8 entrenado (desarrollo)
│   └── boliche.onnx           # Modelo exportado (producción)
├── main.py                    # Punto de entrada FastAPI
├── export_onnx.py             # Script para convertir .pt → .onnx
├── boliche.spec               # Configuración de PyInstaller
├── build.bat                  # Script de compilación a .exe
├── lanzar_carriles.bat        # Lanzador de 2 carriles (desarrollo)
├── lanzar_carriles_exe.bat    # Lanzador de 2 carriles (producción .exe)
├── requirements.txt
└── README.md
```

---

## Máquina de estados del tiro

| Estado | Descripción | Transición |
|---|---|---|
| `ESPERANDO` | Esperando que entre la bola al carril | Bola detectada → `BOLA DETECTADA` |
| `BOLA DETECTADA` | Bola en movimiento hacia los pinos | Bola deja de verse → `ESTABILIZANDO` |
| `ESTABILIZANDO` | Espera mínimo 7 s y que el conteo suavizado se mantenga estable 2 s (tope 20 s) | Estable o timeout → `TIRO REGISTRADO` |
| `TIRO REGISTRADO` | Tiro contado y agregado al marcador | Cooldown 10 s → `ESPERANDO` |

---

## Conteo de pinos derribados

El sistema **solo detecta pinos de pie** y calcula los derribados por sustracción:

- **Tiro 1:** `derribados = 10 - pinos_de_pie_detectados`
- **Tiro 2:** `derribados = restantes_del_tiro_1 - pinos_de_pie_detectados`

El conteo usa el **valor más frecuente del último segundo** (filtro de moda) para absorber ruido de frames sueltos. Los pinos pasan por un **PinValidator con tracking IoU** que requiere 0.5 s de presencia continua para confirmar un pin como real.

---

## Configuración avanzada

| Archivo | Variable | Valor | Descripción |
|---|---|---|---|
| `vision/shot_state.py` | `SETTLE_SECONDS` | `7.0` | Espera mínima en ESTABILIZANDO |
| `vision/shot_state.py` | `STABLE_WINDOW_SECONDS` | `2.0` | Segundos estables para confirmar |
| `vision/shot_state.py` | `MAX_SETTLE_SECONDS` | `20.0` | Tope si nunca se estabiliza |
| `vision/shot_state.py` | `COOLDOWN_SECONDS` | `10.0` | Tiempo entre tiros |
| `vision/pipeline.py` | `PROCESS_INTERVAL` | `0.066` | Intervalo de procesamiento (~15 FPS) |
| `vision/detector_onnx.py` | `pin_threshold` | `0.35` | Umbral de confianza para pinos |
| `vision/detector_onnx.py` | `infer_size` | `480` | Tamaño de inferencia del modelo |

---

## Solución de problemas

**La cámara no abre:**
- Verifica el índice en la pantalla de setup o en `vision/camera.py`
- En Linux: `sudo usermod -a -G video $USER`

**El modelo no detecta pinos:**
- Ajusta la iluminación del carril
- Baja `pin_threshold` en el detector
- Reentrena con más fotos de tu carril específico

**El tiro tarda ~20 s en registrarse:**
- El conteo de pinos nunca se mantuvo estable 2 s seguidos
- Puede deberse a personas cruzando frente a la cámara o sobreexposición
- Sube `SMOOTH_WINDOW_SECONDS` a `1.5` o `2.0`

**El .exe se congela al iniciar:**
- Verifica que `models/boliche.onnx` esté incluido en la carpeta dist
- Si usaste PyTorch en lugar de ONNX, la inferencia será extremadamente lenta (~12 s por frame)

---

## Demo

[**Ver demo interactiva**](https://sistema-de-deteccion-de-pinos-de-bo.vercel.app/) — réplica de la interfaz con partida y cámara simuladas

## Licencia

Uso académico. 
