#!/usr/bin/env python3
"""MH Daily Content Pipeline - ingest module.

Receives an editorial JSON package and creates a safe work folder with
separated files. This module intentionally does not generate media and does not
write to external systems.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REQUIRED_FIELDS = [
    "schema_version",
    "date",
    "title",
    "slug",
    "lesson_markdown",
    "voice_script",
    "scenes",
    "subtitles_srt",
]

OPTIONAL_METADATA_FIELDS = ["project", "status", "source", "social", "tags"]


class IngestError(Exception):
    """User-facing ingest error."""


class ValidationError(IngestError):
    """Raised when the input package is invalid."""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convierte un paquete JSON editorial en una carpeta de trabajo segura."
    )
    parser.add_argument("json_path", help="Ruta del paquete JSON de entrada.")
    parser.add_argument(
        "--output-dir",
        default="output",
        help="Directorio base de salida. Por defecto: output",
    )
    return parser.parse_args(argv)


def load_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as file_obj:
            data = json.load(file_obj)
    except FileNotFoundError as exc:
        raise IngestError(f"No se encontró el archivo de entrada: {path}") from exc
    except PermissionError as exc:
        raise IngestError(f"Sin permiso para leer el archivo de entrada: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValidationError(
            f"JSON inválido en línea {exc.lineno}, columna {exc.colno}: {exc.msg}"
        ) from exc

    if not isinstance(data, dict):
        raise ValidationError("El JSON raíz debe ser un objeto.")
    return data


def validate_package(data: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    missing = [field for field in REQUIRED_FIELDS if field not in data]
    if missing:
        raise ValidationError("Faltan campos obligatorios: " + ", ".join(missing))

    text_fields = [
        "schema_version",
        "date",
        "title",
        "slug",
        "lesson_markdown",
        "voice_script",
        "subtitles_srt",
    ]
    for field in text_fields:
        if not isinstance(data[field], str) or not data[field].strip():
            raise ValidationError(f"El campo '{field}' debe ser texto no vacío.")

    try:
        datetime.strptime(data["date"], "%Y-%m-%d")
    except ValueError as exc:
        raise ValidationError("El campo 'date' debe usar el formato YYYY-MM-DD.") from exc

    if not isinstance(data["scenes"], list):
        raise ValidationError("El campo 'scenes' debe ser una lista.")
    if not data["scenes"]:
        warnings.append("La lista de escenas está vacía; se generará 03_escenas.json vacío.")
    for index, scene in enumerate(data["scenes"], start=1):
        if not isinstance(scene, dict):
            raise ValidationError(f"La escena #{index} debe ser un objeto.")

    if "source" in data and not isinstance(data["source"], dict):
        raise ValidationError("El campo opcional 'source' debe ser un objeto.")
    if "social" in data and not isinstance(data["social"], dict):
        raise ValidationError("El campo opcional 'social' debe ser un objeto.")
    if "tags" in data and not isinstance(data["tags"], list):
        raise ValidationError("El campo opcional 'tags' debe ser una lista.")

    return warnings


def sanitize_slug(slug: str) -> tuple[str, list[str]]:
    warnings: list[str] = []
    original = slug
    normalized = slug.strip().lower()
    normalized = re.sub(r"[\\/]+", "-", normalized)
    normalized = re.sub(r"[^a-z0-9._-]+", "-", normalized)
    normalized = re.sub(r"[-_]{2,}", "-", normalized)
    normalized = normalized.strip(".-_ ")

    if normalized in {"", ".", ".."}:
        raise ValidationError("El slug queda vacío o inseguro después de sanitizarlo.")
    if ".." in normalized:
        normalized = normalized.replace("..", ".")
    if normalized != original:
        warnings.append(f"Slug sanitizado: '{original}' -> '{normalized}'.")
    return normalized, warnings


def resolve_output_base(output_dir: str) -> Path:
    base = Path(output_dir).expanduser().resolve()
    return base


def unique_work_dir(base: Path, date_value: str, slug: str) -> Path:
    base_name = f"{date_value}_{slug}"
    candidate = (base / base_name).resolve()
    ensure_inside_base(base, candidate)
    if not candidate.exists():
        return candidate

    version = 2
    while True:
        candidate = (base / f"{base_name}_v{version}").resolve()
        ensure_inside_base(base, candidate)
        if not candidate.exists():
            return candidate
        version += 1


def ensure_inside_base(base: Path, target: Path) -> None:
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise IngestError("La ruta de salida calculada queda fuera del directorio permitido.") from exc


def atomic_write_text(path: Path, content: str) -> None:
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=str(path.parent),
            delete=False,
            prefix=f".{path.name}.",
            suffix=".tmp",
        ) as temp_file:
            temp_name = temp_file.name
            temp_file.write(content)
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.replace(temp_name, path)
    except Exception:
        if temp_name:
            try:
                Path(temp_name).unlink(missing_ok=True)
            except OSError:
                pass
        raise


def build_metadata(data: dict[str, Any], slug: str) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "schema_version": data["schema_version"],
        "date": data["date"],
        "title": data["title"],
        "slug": slug,
    }
    for field in OPTIONAL_METADATA_FIELDS:
        if field in data:
            metadata[field] = data[field]
    return metadata


def build_report(
    input_path: Path,
    work_dir: Path,
    created_files: list[str],
    validations: list[str],
    warnings: list[str],
) -> str:
    warning_lines = warnings if warnings else ["Sin advertencias."]
    return "\n".join(
        [
            "MH DAILY CONTENT PIPELINE - INGEST REPORT",
            f"Fecha/hora de ejecución (UTC): {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
            f"Archivo de entrada: {input_path}",
            f"Carpeta generada: {work_dir}",
            "",
            "Archivos creados:",
            *[f"- {name}" for name in created_files],
            "",
            "Validaciones superadas:",
            *[f"- {item}" for item in validations],
            "",
            "Advertencias:",
            *[f"- {item}" for item in warning_lines],
            "",
        ]
    )


def ingest(input_path: Path, output_dir: str = "output") -> tuple[Path, list[str], list[str]]:
    data = load_json(input_path)
    warnings = validate_package(data)
    slug, slug_warnings = sanitize_slug(data["slug"])
    warnings.extend(slug_warnings)

    base = resolve_output_base(output_dir)
    base.mkdir(parents=True, exist_ok=True)
    work_dir = unique_work_dir(base, data["date"], slug)
    created_files: list[str] = []

    validations = [
        "JSON válido y raíz de tipo objeto.",
        "Campos obligatorios presentes.",
        "Tipos básicos validados.",
        "Fecha validada con formato YYYY-MM-DD.",
        "Slug normalizado y seguro.",
        "Carpeta de salida dentro del directorio permitido.",
    ]

    files: dict[str, str] = {
        "01_leccion.md": data["lesson_markdown"],
        "02_guion_voz.txt": data["voice_script"],
        "03_escenas.json": json.dumps(data["scenes"], ensure_ascii=False, indent=2) + "\n",
        "04_subtitulos.srt": data["subtitles_srt"],
        "05_social.json": json.dumps(data.get("social", {}), ensure_ascii=False, indent=2) + "\n",
        "metadata.json": json.dumps(build_metadata(data, slug), ensure_ascii=False, indent=2) + "\n",
    }

    try:
        work_dir.mkdir(parents=False, exist_ok=False)
        for filename, content in files.items():
            atomic_write_text(work_dir / filename, content)
            created_files.append(filename)
        report = build_report(input_path.resolve(), work_dir, created_files + ["ingest_report.txt"], validations, warnings)
        atomic_write_text(work_dir / "ingest_report.txt", report)
        created_files.append("ingest_report.txt")
    except Exception as exc:
        explanation = work_dir / "INGEST_ERROR.txt"
        try:
            if work_dir.exists():
                atomic_write_text(explanation, f"Error durante ingest: {exc}\n")
        except Exception:
            pass
        raise IngestError(
            f"Error al escribir la carpeta de trabajo. Se dejó explicación en: {explanation}"
        ) from exc

    return work_dir, created_files, warnings


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        work_dir, created_files, warnings = ingest(Path(args.json_path), args.output_dir)
    except IngestError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print("Ingest completado correctamente.")
    print(f"Carpeta: {work_dir}")
    print(f"Archivos creados: {len(created_files)}")
    if warnings:
        print("Advertencias:")
        for warning in warnings:
            print(f"- {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
