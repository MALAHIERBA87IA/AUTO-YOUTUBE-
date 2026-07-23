# MH Telegram Receiver

Segunda pieza del **MH DAILY CONTENT PIPELINE**. Este módulo corre en Termux, usa long polling con la Telegram Bot API, recibe paquetes `.json` enviados como documentos a un bot privado, los guarda de forma segura y ejecuta el módulo existente `mh_daily_ingest`.

No genera voz, video, imágenes, B-roll, publicaciones, base de datos, servidor HTTP, interfaz gráfica ni escribe en Obsidian.

## Requisitos

- Android con Termux.
- Python 3.
- Un bot de Telegram creado con BotFather.
- El módulo `mh_daily_ingest/` ya presente en este repositorio.
- Solo biblioteca estándar de Python; no hay dependencias externas.

## Estructura de carpetas

```text
mh_telegram_receiver/
├── README.md
├── mh_telegram_receiver.py
├── config.example.env
├── inbox/
│   └── .gitkeep
├── processed/
│   └── .gitkeep
├── failed/
│   └── .gitkeep
├── logs/
│   └── .gitkeep
└── tests/
    └── test_receiver.py
```

- `inbox/`: descarga temporal segura de JSON recibidos.
- `processed/`: paquetes movidos aquí cuando `mh_daily_ingest` termina correctamente.
- `failed/`: paquetes movidos aquí cuando la descarga o el ingest fallan.
- `logs/receiver.log`: log local sin imprimir tokens completos.

## Instalación en Termux

```bash
pkg update
pkg install python git
cd ~
git clone <URL_DE_TU_REPOSITORIO>
cd AUTO-YOUTUBE-
```

Si ya tienes el repositorio en Termux:

```bash
cd ~/AUTO-YOUTUBE-
git pull
```

## Configuración segura de variables de entorno

El receptor lee estas variables obligatorias:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_ALLOWED_USER_ID`

Variables opcionales:

- `MH_PIPELINE_ROOT`: ruta absoluta al repositorio. Si no se define, se calcula desde la ubicación del script.
- `MH_MAX_JSON_BYTES`: tamaño máximo permitido para el JSON. Por defecto: `1048576` bytes.

### Opción 1: export manual en la sesión actual

> Importante: no subas tokens ni IDs personales a GitHub.

```bash
export TELEGRAM_BOT_TOKEN="TOKEN_DEL_BOT"
export TELEGRAM_ALLOWED_USER_ID="ID_NUMERICO"
export MH_PIPELINE_ROOT="$HOME/AUTO-YOUTUBE-"
export MH_MAX_JSON_BYTES="1048576"
```

Ejemplo de formato, reemplazando con tus valores reales:

```bash
export TELEGRAM_BOT_TOKEN="8879014489:AAHRM2F5_kXJmrRx0U7q6-fFqHG10vKqDvo"
export TELEGRAM_ALLOWED_USER_ID="ID_NUMERICO"
```

### Opción 2: archivo local no versionado

Crea un archivo fuera del repositorio o un archivo local ignorado por Git:

```bash
nano ~/.mh_pipeline_env
```

Contenido sugerido:

```bash
export TELEGRAM_BOT_TOKEN="TOKEN_DEL_BOT"
export TELEGRAM_ALLOWED_USER_ID="ID_NUMERICO"
export MH_PIPELINE_ROOT="$HOME/AUTO-YOUTUBE-"
export MH_MAX_JSON_BYTES="1048576"
```

Cárgalo antes de iniciar el receptor:

```bash
. ~/.mh_pipeline_env
```

También existe `mh_telegram_receiver/config.example.env` como plantilla. No copies secretos reales a archivos versionados.

## Cómo obtener el ID numérico del usuario autorizado

Opciones sencillas:

1. Escribe a un bot como `@userinfobot` o `@RawDataBot` desde tu cuenta de Telegram y copia el campo `id` numérico.
2. Temporalmente, consulta `getUpdates` desde una terminal después de escribirle a tu bot. No pegues el token en capturas, issues ni commits.

El valor debe ser un número, por ejemplo:

```bash
export TELEGRAM_ALLOWED_USER_ID="123456789"
```

## Cómo iniciar el receptor

Desde la raíz del repositorio:

```bash
python mh_telegram_receiver/mh_telegram_receiver.py
```

El receptor se queda activo usando long polling. Cuando reciba un documento `.json` del usuario autorizado:

1. lo descarga a `mh_telegram_receiver/inbox/`,
2. ejecuta `mh_daily_ingest/mh_daily_ingest.py`,
3. escribe resultados en `mh_daily_ingest/output/`,
4. mueve el JSON a `processed/` si todo sale bien,
5. lo mueve a `failed/` si algo falla,
6. responde por Telegram con el resumen.

Para verificar solo la configuración sin entrar al bucle infinito:

```bash
python mh_telegram_receiver/mh_telegram_receiver.py --once
```

## Cómo detenerlo

En Termux, presiona:

```bash
CTRL+C
```

El programa captura la interrupción y termina sin borrar archivos.

## Comandos del bot

- `/start`: explica brevemente que acepta archivos `.json`.
- `/status`: muestra hora de inicio, paquetes procesados, paquetes fallidos y último resultado.
- `/help`: explica cómo enviar un archivo JSON válido.

No se implementan otros comandos en esta fase.

## Cómo probarlo

Desde la raíz del repositorio:

```bash
python -m unittest discover -s mh_daily_ingest/tests -v
python -m unittest discover -s mh_telegram_receiver/tests -v
```

Las pruebas del receptor usan mocks y no se conectan realmente a Telegram.

## Seguridad aplicada

- Solo responde al `TELEGRAM_ALLOWED_USER_ID` configurado.
- Rechaza usuarios no autorizados.
- Rechaza mensajes sin documento JSON.
- Rechaza archivos cuya extensión no sea `.json`.
- Rechaza archivos más grandes que `MH_MAX_JSON_BYTES`.
- No acepta URLs externas como entrada del pipeline.
- Sanitiza nombres locales para impedir path traversal.
- No sobrescribe archivos existentes; crea variantes únicas.
- No borra archivos.
- No ejecuta contenido del JSON.
- Invoca `mh_daily_ingest` con `subprocess.run` y lista de argumentos, sin `shell=True`.
- Define timeout para el ingest.
- Maneja errores de Telegram con backoff sencillo en el loop principal.
- No imprime el token completo en terminal, logs ni respuestas.
- Verifica que rutas calculadas permanezcan dentro del proyecto.

## Logs

Verifica logs locales con:

```bash
tail -n 100 mh_telegram_receiver/logs/receiver.log
```

El log puede mostrar errores operativos, usuarios rechazados y eventos del receptor. No debe mostrar el token completo.

## Errores comunes

### `ERROR: Falta la variable de entorno TELEGRAM_BOT_TOKEN.`

Carga tus variables antes de iniciar:

```bash
. ~/.mh_pipeline_env
```

### `ERROR: Falta la variable de entorno TELEGRAM_ALLOWED_USER_ID.`

Define el ID numérico de tu usuario de Telegram:

```bash
export TELEGRAM_ALLOWED_USER_ID="123456789"
```

### El bot responde `No autorizado.`

El usuario que escribió al bot no coincide con `TELEGRAM_ALLOWED_USER_ID`.

### El bot rechaza el archivo por tamaño

Reduce el JSON o aumenta el límite con cautela:

```bash
export MH_MAX_JSON_BYTES="2097152"
```

### `mh_daily_ingest falló...`

El receptor funcionó, pero el paquete no pasó las validaciones de `mh_daily_ingest`. Revisa el mensaje de error y el archivo movido a `mh_telegram_receiver/failed/`.
