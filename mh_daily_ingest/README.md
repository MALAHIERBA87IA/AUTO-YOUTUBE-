# MH Daily Ingest

Primer módulo del flujo **MH DAILY CONTENT PIPELINE** para ejecutarse en Termux sobre Android.

Este programa recibe un paquete JSON con contenido editorial generado por IA, valida su estructura y crea una carpeta de trabajo con archivos separados. Esta versión **solo ingiere y organiza información**: no genera audio, video, imágenes, bases de datos, servidores, interfaces gráficas, Telegram ni escribe en Obsidian.

## Requisitos

- Android con Termux instalado.
- Python 3.
- Biblioteca estándar de Python únicamente; no requiere dependencias externas.
- Espacio de escritura en la carpeta del proyecto.

## Instalación en Termux

```bash
pkg update
pkg install python git
cd ~
git clone <URL_DE_TU_REPOSITORIO>
cd AUTO-YOUTUBE-/mh_daily_ingest
```

Si todavía no usas GitHub, también puedes copiar la carpeta `mh_daily_ingest` completa a Termux y entrar en ella:

```bash
cd /ruta/a/mh_daily_ingest
```

## Ejecución

Desde la carpeta `mh_daily_ingest`:

```bash
python mh_daily_ingest.py examples/paquete_ejemplo.json
```

El directorio de salida por defecto es `output/`. Para cambiarlo:

```bash
python mh_daily_ingest.py examples/paquete_ejemplo.json --output-dir /ruta/segura/de/salida
```

## Estructura esperada del JSON

Campos obligatorios:

- `schema_version`
- `date` con formato `YYYY-MM-DD`
- `title`
- `slug`
- `lesson_markdown`
- `voice_script`
- `scenes`
- `subtitles_srt`

Ejemplo mínimo compatible:

```json
{
  "schema_version": "1.0",
  "date": "2026-07-24",
  "title": "Título de la lección",
  "slug": "titulo-de-la-leccion",
  "lesson_markdown": "# Título\n\nContenido completo de la lección.",
  "voice_script": "Texto completo para la voz en off.",
  "scenes": [],
  "subtitles_srt": "1\n00:00:00,000 --> 00:00:05,000\nTexto del subtítulo."
}
```

También se aceptan campos opcionales como `project`, `status`, `source`, `social` y `tags`. Revisa `examples/paquete_ejemplo.json` para ver un paquete completo.

## Archivos generados

Para un paquete con fecha `2026-07-24` y slug `titulo-de-la-leccion`, el programa crea:

```text
output/2026-07-24_titulo-de-la-leccion/
├── 01_leccion.md
├── 02_guion_voz.txt
├── 03_escenas.json
├── 04_subtitulos.srt
├── 05_social.json
├── metadata.json
└── ingest_report.txt
```

Si la carpeta ya existe, nunca la sobrescribe. Crea variantes como:

```text
output/2026-07-24_titulo-de-la-leccion_v2/
output/2026-07-24_titulo-de-la-leccion_v3/
```

## Seguridad aplicada

- Nunca borra archivos.
- Nunca sobrescribe carpetas existentes.
- Sanitiza el `slug` para bloquear rutas peligrosas como `../`.
- Valida campos obligatorios y tipos básicos.
- Rechaza JSON inválido con mensajes claros.
- No ejecuta ningún contenido del JSON.
- Calcula rutas de salida dentro del directorio permitido.
- Escribe primero archivos temporales y luego los renombra.
- Si ocurre un error durante la escritura, intenta dejar `INGEST_ERROR.txt` dentro de la carpeta afectada.

## Pruebas

Desde la carpeta `mh_daily_ingest`:

```bash
python -m unittest discover -s tests -v
```

Las pruebas cubren:

- paquete válido,
- JSON roto,
- campo obligatorio faltante,
- slug con caracteres peligrosos,
- carpeta existente,
- lista de escenas vacía,
- error de escritura simulado.

## Errores comunes

### `ERROR: JSON inválido...`

El archivo no es JSON válido. Revisa comillas, comas y llaves.

### `ERROR: Faltan campos obligatorios...`

Agrega todos los campos requeridos antes de ejecutar el ingest.

### `ERROR: El campo 'date' debe usar el formato YYYY-MM-DD.`

Usa una fecha como `2026-07-24`, no `24/07/2026`.

### El slug cambia en la salida

Es normal si el slug contiene espacios, barras, acentos o símbolos. El programa lo normaliza para crear una ruta segura.

## Comandos exactos para Termux

```bash
pkg update
pkg install python git
cd ~
git clone <URL_DE_TU_REPOSITORIO>
cd AUTO-YOUTUBE-/mh_daily_ingest
python mh_daily_ingest.py examples/paquete_ejemplo.json
python -m unittest discover -s tests -v
```
