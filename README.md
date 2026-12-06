# Sistema de detección de pinos
 
Sistema de visión por computadora para detectar y contar pinos de boliche en tiempo real, con marcador en línea estilo Excel. Utiliza una cámara USB, un modelo YOLOv8 entrenado a medida y un backend FastAPI con WebSocket para transmitir el estado del juego al navegador.
 
---
 
## Características
 
- **Detección en tiempo real** de pinos de pie con YOLOv8 nano fine-tuneado (`boliche.pt`)
- **Máquina de estados** de tiro: `ESPERANDO → BOLA DETECTADA → ESTABILIZANDO → TIRO REGISTRADO`
- **Marcador estilo Excel** con tiros individuales por frame y puntaje acumulado progresivo
- **Reglas del juego**: 10 frames por jugador, chuza (strike), spare, soporte 1–4 jugadores
- **Transmisión en vivo** por WebSocket al frontend
- **Exportación automática** a Excel (`.xlsx`) del historial de cada partida
- **Corrección manual** de pinos desde la interfaz web
- **Cuenta regresiva entre tiros** (5-4-3-2-1-¡Comienza!) con aviso del jugador o de la ronda; la visión queda en pausa hasta que termina
- **Botones de control**: limpiar contador manual y reiniciar partida (con confirmación)
- **Soporte de cámara USB** (configurable por índice de dispositivo)
 
---
 
## Stack tecnológico
 
| Componente | Tecnología |
|---|---|
| Backend | FastAPI, Uvicorn |
| Visión | OpenCV, Ultralytics YOLOv8 |
| Modelo | YOLOv8 nano fine-tuneado con dataset propio (Roboflow) |
| Frontend | HTML + CSS + JavaScript vanilla, WebSocket |
| Almacenamiento | openpyxl (archivos `.xlsx`) |
 
---
 
## Requisitos
 
- Python 3.10 o superior
- Linux, macOS o Windows
- Cámara USB (o IP como alternativa)
- ~500 MB de espacio libre
 
---
 
## Instalación
 
### 1. Clonar el repositorio
 
```bash
git clone https://github.com/laloxzvd117/Sistema-de-detecci-n-de-pinos-de-boliche.git
cd Sistema-de-detecci-n-de-pinos-de-boliche
```
 
### 2. Crear entorno virtual
 
```bash
python3 -m venv venv
source venv/bin/activate      # Linux / macOS
# venv\Scripts\activate       # Windows
```
 
### 3. Instalar dependencias
 
```bash
pip install -r requirements.txt
```
 
### 4. Verificar el modelo
 
Asegúrate de que `models/boliche.pt` existe en el repositorio (o colócalo manualmente si no viene incluido).
 
### 5. Configurar el índice de la cámara
 
Abre `vision/camera.py` y ajusta el índice del dispositivo. Por defecto es `2`:
 
```python
CAMERA_INDEX = 2   # Cambia a 0, 1, 2... según tu sistema
```
 
Para listar cámaras disponibles en Linux:
 
```bash
v4l2-ctl --list-devices
```
 
---
 
## Uso
 
### Iniciar el servidor
 
```bash
python main.py
```
 
El servidor queda disponible en:
 
```
http://localhost:8000
```
 
### Flujo de juego
 
1. Abre el navegador en `http://localhost:8000/setup`
2. Ingresa nombre del equipo y los jugadores (1 a 4)
3. Haz clic en **Iniciar partida**
4. La vista de juego muestra:
   - Cámara con detecciones superpuestas
   - Estado de visión en vivo
   - Aviso de turno con cuenta regresiva antes de cada tiro
   - Marcador con tiros y puntaje acumulado
   - Corrección manual de pinos, con botones para limpiar el contador y reiniciar la partida
5. Al finalizar, los resultados se exportan a `exports/<equipo>_<fecha>.xlsx`
 
---
 
## Estructura del proyecto
 
```
Juego_Boliche/
├── api/
│   ├── routes.py           # Endpoints REST
│   └── websocket.py        # Canal WebSocket para el marcador en vivo
├── game/
│   ├── logic.py            # Reglas del juego (frames, chuzas, spares, turnos)
│   └── models.py           # Dataclasses: Shot, Frame, Player, Game
├── vision/
│   ├── camera.py           # Captura de video de la cámara USB
│   ├── detector.py         # Detector YOLOv8 de pinos y bola
│   ├── shot_state.py       # Máquina de estados del ciclo del tiro
│   └── pipeline.py         # Orquesta cámara + detector + lógica
├── storage/
│   └── excel_writer.py     # Exporta partidas a archivos .xlsx
├── static/
│   ├── game.js             # Lógica del frontend y WebSocket
│   └── style.css           # Estilos del marcador
├── templates/
│   ├── setup.html          # Pantalla de configuración de partida
│   ├── juego.html          # Pantalla principal con cámara y marcador
│   └── resultados.html     # Pantalla de resultados finales
├── models/
│   └── boliche.pt          # Modelo YOLOv8 entrenado
├── main.py                 # Punto de entrada FastAPI
├── requirements.txt
└── README.md
```
 
---
 
## Máquina de estados del tiro
 
| Estado | Descripción | Transición |
|---|---|---|
| `ESPERANDO` | Esperando que entre la bola al carril | Bola detectada → `BOLA DETECTADA` |
| `BOLA DETECTADA` | Bola en movimiento hacia los pinos | Bola deja de verse → `ESTABILIZANDO` |
| `ESTABILIZANDO` | Espera mínimo 7 s y que el conteo suavizado de pinos se mantenga estable 2 s (tope 20 s) | Estable o timeout → `TIRO REGISTRADO` |
| `TIRO REGISTRADO` | Tiro contado y agregado al marcador | Cooldown → `ESPERANDO` |
 
---
 
## Conteo de pinos derribados
 
El sistema **solo detecta pinos de pie** y calcula los derribados por sustracción:
 
- **Tiro 1:** `derribados = 10 - pinos_de_pie_detectados`
- **Tiro 2:** `derribados = restantes_del_tiro_1 - pinos_de_pie_detectados`
 
Esto evita confundir pinos que ya estaban derribados con pinos recién tumbados.
 
El conteo que se usa no es el del frame actual sino el **valor más frecuente del último segundo**. Un frame suelto mal detectado (alguien cruza frente a la cámara, un reflejo) deja de reiniciar la ventana de estabilidad y de contaminar el resultado final. Un cambio real sí mueve la moda en ~0,5 s y reinicia la ventana como debe ser.
 
### Puntaje
 
El puntaje es la **suma simple** de los pinos derribados, sin los bonos oficiales de chuza y spare, tal como lo lleva en papel el Centro Deportivo Veracruzano. El frame 10 tampoco otorga tiro extra: una chuza ahí cierra el frame con un solo tiro. El máximo posible de una partida es **100 puntos**.
 
---
 
## Ciclo de turno y pausa de visión
 
Para que la cámara no cuente tiros mientras el jugador se acomoda, la visión se pausa entre tiros:
 
1. Se registra un tiro y el pipeline **se pausa solo**.
2. El backend emite un evento `turn` por WebSocket indicando qué sigue: `next_player`, `next_round` o `next_shot`.
3. El navegador muestra el aviso con el nombre del jugador y la cuenta regresiva.
4. Al terminar, el navegador llama a `POST /api/resume` y la visión se reanuda.
 
La partida **arranca pausada**, así que el primer tiro también lleva su cuenta regresiva.
 
### Endpoints relacionados
 
| Método | Ruta | Descripción |
|---|---|---|
| `GET` | `/api/turn` | Turno actual, para lanzar la primera cuenta regresiva al cargar la página |
| `POST` | `/api/resume` | Reanuda la visión al terminar la cuenta regresiva (idempotente) |
| `POST` | `/api/reset` | Reinicia la partida y borra el marcador |
 
---
 
## Configuración avanzada
 
Variables ajustables en el código:
 
| Archivo | Variable | Valor por defecto | Descripción |
|---|---|---|---|
| `vision/shot_state.py` | `SETTLE_SECONDS` | `7.0` | Espera mínima en `ESTABILIZANDO` |
| `vision/shot_state.py` | `STABLE_WINDOW_SECONDS` | `2.0` | Segundos con el mismo conteo para confirmar que los pinos ya no se mueven |
| `vision/shot_state.py` | `MAX_SETTLE_SECONDS` | `20.0` | Tope de seguridad si el conteo nunca se estabiliza |
| `vision/shot_state.py` | `SMOOTH_WINDOW_SECONDS` | `1.0` | Ventana sobre la que se toma el conteo más frecuente de pinos |
| `vision/shot_state.py` | `DROP_MIN_PINS` | `2` | Pinos que deben bajar para disparar el respaldo cuando no se ve la bola |
| `vision/shot_state.py` | `DROP_CONFIRM_SECONDS` | `0.7` | Segundos que debe sostenerse esa caída para confirmarla |
| `vision/shot_state.py` | `COOLDOWN_SECONDS` | `3.0` | Tiempo mínimo entre tiros |
| `vision/detector.py` | `pin_threshold` | `0.35` | Umbral de confianza YOLO para pinos |
| `vision/detector.py` | `infer_size` | `480` | Tamaño de inferencia del modelo |
| `vision/camera.py` | `CAMERA_INDEX` | `2` | Índice del dispositivo de video |
| `static/game.js` | `COUNTDOWN_SECONDS` | `5` | Duración de la cuenta regresiva antes de cada tiro |
 
---
 
## Solución de problemas
 
**La cámara no abre:**
- Verifica el índice en `vision/camera.py`
- En Linux, asegúrate que tu usuario pertenece al grupo `video`: `sudo usermod -a -G video $USER`
 
**El modelo no detecta pinos:**
- Ajusta la iluminación del carril
- Baja `pin_threshold` en `vision/detector.py`
- Reentrena con más fotos de tu carril específico
 
**El navegador muestra "Desconectado":**
- Verifica que el servidor FastAPI esté corriendo
- Revisa la consola del navegador por errores de WebSocket
 
**El tiro tarda ~20 s en registrarse (`timeout` en el log):**
- El conteo de pinos nunca se mantuvo estable 2 s seguidos
- Suele deberse a personas que cruzan frente a la cámara o a sobreexposición de la imagen
- El filtro de moda absorbe el ruido de frames sueltos; si el detector oscila la mitad del tiempo, sube `SMOOTH_WINDOW_SECONDS` a `1.5` o `2.0`
- Si persiste, reubica la cámara o baja la exposición
 
**Los cambios en CSS o JavaScript no se ven:**
- `main.py` incluye un middleware que envía `Cache-Control: no-store` en `/static`, así que basta con recargar
- Si aun así persiste, fuerza la recarga con `Ctrl+Shift+R`
 
---
 
## Autor
 
**Eduardo** — Instituto Tecnológico de México, campus Veracruz
Proyecto académico de Ingeniería en Sistemas Computacionales
 
---
 
## Licencia
 
Uso académico. Modelo y dataset propiedad del autor.
 
