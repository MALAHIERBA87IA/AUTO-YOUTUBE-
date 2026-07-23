#!/usr/bin/env python3
"""Private Telegram receiver for MH DAILY CONTENT PIPELINE.

Uses Telegram Bot API long polling with the Python standard library only.
Receives JSON documents from one authorized user, stores them safely, invokes
mh_daily_ingest, and moves packages to processed/ or failed/.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_MAX_JSON_BYTES = 1024 * 1024
POLL_TIMEOUT_SECONDS = 30
INGEST_TIMEOUT_SECONDS = 60
MAX_TELEGRAM_MESSAGE = 3900


class ReceiverError(Exception):
    """User-facing receiver error."""


@dataclass
class ReceiverConfig:
    token: str
    allowed_user_id: int
    root: Path
    max_json_bytes: int = DEFAULT_MAX_JSON_BYTES

    @property
    def receiver_dir(self) -> Path:
        return self.root / "mh_telegram_receiver"

    @property
    def ingest_script(self) -> Path:
        return self.root / "mh_daily_ingest" / "mh_daily_ingest.py"

    @property
    def ingest_output_dir(self) -> Path:
        return self.root / "mh_daily_ingest" / "output"

    @property
    def inbox_dir(self) -> Path:
        return self.receiver_dir / "inbox"

    @property
    def processed_dir(self) -> Path:
        return self.receiver_dir / "processed"

    @property
    def failed_dir(self) -> Path:
        return self.receiver_dir / "failed"

    @property
    def logs_dir(self) -> Path:
        return self.receiver_dir / "logs"


@dataclass
class ReceiverStats:
    started_at: str
    processed: int = 0
    failed: int = 0
    last_result: str = "Sin paquetes procesados todavía."


def load_config_from_env() -> ReceiverConfig:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise ReceiverError("Falta la variable de entorno TELEGRAM_BOT_TOKEN.")

    allowed_user_id_raw = os.environ.get("TELEGRAM_ALLOWED_USER_ID", "").strip()
    if not allowed_user_id_raw:
        raise ReceiverError("Falta la variable de entorno TELEGRAM_ALLOWED_USER_ID.")
    try:
        allowed_user_id = int(allowed_user_id_raw)
    except ValueError as exc:
        raise ReceiverError("TELEGRAM_ALLOWED_USER_ID debe ser un número entero.") from exc

    root = Path(os.environ.get("MH_PIPELINE_ROOT", Path(__file__).resolve().parents[1])).expanduser().resolve()

    max_bytes_raw = os.environ.get("MH_MAX_JSON_BYTES", str(DEFAULT_MAX_JSON_BYTES)).strip()
    try:
        max_json_bytes = int(max_bytes_raw)
    except ValueError as exc:
        raise ReceiverError("MH_MAX_JSON_BYTES debe ser un número entero.") from exc
    if max_json_bytes <= 0:
        raise ReceiverError("MH_MAX_JSON_BYTES debe ser mayor que cero.")

    return ReceiverConfig(token=token, allowed_user_id=allowed_user_id, root=root, max_json_bytes=max_json_bytes)


def mask_token(token: str) -> str:
    if len(token) <= 8:
        return "***"
    return f"{token[:4]}...{token[-4:]}"


def ensure_inside(base: Path, target: Path) -> None:
    try:
        target.resolve().relative_to(base.resolve())
    except ValueError as exc:
        raise ReceiverError("La ruta calculada queda fuera del directorio permitido.") from exc


def setup_logging(logs_dir: Path) -> logging.Logger:
    logs_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("mh_telegram_receiver")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    formatter = logging.Formatter("%(asctime)s UTC %(levelname)s %(message)s")
    handler = logging.FileHandler(logs_dir / "receiver.log", encoding="utf-8")
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    return logger


def safe_filename(name: str, fallback: str = "paquete.json") -> str:
    base = Path(name or fallback).name
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._ ")
    if not safe:
        safe = fallback
    if not safe.lower().endswith(".json"):
        safe += ".json"
    return safe


def unique_path(directory: Path, filename: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    candidate = (directory / filename).resolve()
    ensure_inside(directory, candidate)
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    counter = 2
    while True:
        variant = (directory / f"{stem}_v{counter}{suffix}").resolve()
        ensure_inside(directory, variant)
        if not variant.exists():
            return variant
        counter += 1


def atomic_write_bytes(path: Path, content: bytes) -> None:
    temp_path = unique_path(path.parent, f".{path.name}.tmp")
    try:
        with temp_path.open("xb") as file_obj:
            file_obj.write(content)
            file_obj.flush()
            os.fsync(file_obj.fileno())
        os.replace(temp_path, path)
    except Exception:
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass
        raise


class TelegramClient:
    def __init__(self, token: str, opener: Any | None = None):
        self.token = token
        self.api_base = f"https://api.telegram.org/bot{token}/"
        self.file_base = f"https://api.telegram.org/file/bot{token}/"
        self.opener = opener or urllib.request.urlopen

    def request(self, method: str, payload: dict[str, Any] | None = None, timeout: int = 40) -> dict[str, Any]:
        data = None
        if payload is not None:
            data = urllib.parse.urlencode(payload).encode("utf-8")
        request = urllib.request.Request(self.api_base + method, data=data)
        try:
            with self.opener(request, timeout=timeout) as response:
                body = response.read()
        except urllib.error.URLError as exc:
            raise ReceiverError(f"Error de red con Telegram: {exc.reason}") from exc
        try:
            decoded = json.loads(body.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise ReceiverError("Telegram devolvió una respuesta no JSON.") from exc
        if not decoded.get("ok"):
            description = decoded.get("description", "sin descripción")
            raise ReceiverError(f"Telegram API devolvió error: {description}")
        return decoded

    def get_updates(self, offset: int | None) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"timeout": POLL_TIMEOUT_SECONDS, "allowed_updates": json.dumps(["message"])}
        if offset is not None:
            payload["offset"] = offset
        return self.request("getUpdates", payload, timeout=POLL_TIMEOUT_SECONDS + 10).get("result", [])

    def send_message(self, chat_id: int, text: str) -> None:
        self.request("sendMessage", {"chat_id": chat_id, "text": text[:MAX_TELEGRAM_MESSAGE]}, timeout=20)

    def get_file_path(self, file_id: str) -> str:
        result = self.request("getFile", {"file_id": file_id}, timeout=20).get("result", {})
        file_path = result.get("file_path")
        if not file_path:
            raise ReceiverError("Telegram no devolvió file_path para el documento.")
        return str(file_path)

    def download_file(self, file_path: str, max_bytes: int) -> bytes:
        if file_path.startswith(("http://", "https://")) or ".." in Path(file_path).parts:
            raise ReceiverError("Telegram devolvió una ruta de archivo insegura.")
        request = urllib.request.Request(self.file_base + urllib.parse.quote(file_path, safe="/"))
        try:
            with self.opener(request, timeout=40) as response:
                content = response.read(max_bytes + 1)
        except urllib.error.URLError as exc:
            raise ReceiverError(f"Error al descargar el archivo desde Telegram: {exc.reason}") from exc
        if len(content) > max_bytes:
            raise ReceiverError(f"El archivo descargado supera el límite de {max_bytes} bytes.")
        return content


class TelegramReceiver:
    def __init__(self, config: ReceiverConfig, client: TelegramClient | None = None, logger: logging.Logger | None = None):
        self.config = config
        self.client = client or TelegramClient(config.token)
        self.stats = ReceiverStats(started_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        self.logger = logger or setup_logging(config.logs_dir)
        self._prepare_directories()

    def _prepare_directories(self) -> None:
        for directory in [self.config.inbox_dir, self.config.processed_dir, self.config.failed_dir, self.config.ingest_output_dir, self.config.logs_dir]:
            directory.mkdir(parents=True, exist_ok=True)
            ensure_inside(self.config.root, directory)
        if not self.config.ingest_script.exists():
            raise ReceiverError(f"No existe el módulo ingest esperado: {self.config.ingest_script}")

    def run_forever(self) -> None:
        self.logger.info("Receiver started. token=%s", mask_token(self.config.token))
        offset: int | None = None
        backoff = 1
        while True:
            try:
                updates = self.client.get_updates(offset)
                backoff = 1
                for update in updates:
                    offset = int(update.get("update_id", 0)) + 1
                    self.handle_update(update)
            except KeyboardInterrupt:
                self.logger.info("Receiver stopped by KeyboardInterrupt.")
                raise
            except ReceiverError as exc:
                self.logger.warning("Recoverable Telegram loop error: %s", exc)
                time.sleep(backoff)
                backoff = min(backoff * 2, 60)

    def handle_update(self, update: dict[str, Any]) -> None:
        message = update.get("message") or {}
        chat = message.get("chat") or {}
        from_user = message.get("from") or {}
        chat_id = chat.get("id")
        user_id = from_user.get("id")
        if chat_id is None or user_id is None:
            return

        if int(user_id) != self.config.allowed_user_id:
            self.logger.warning("Rejected unauthorized user_id=%s", user_id)
            self._safe_reply(chat_id, "No autorizado.")
            return

        text = (message.get("text") or "").strip()
        if text in {"/start", "/start@"}:
            self._safe_reply(chat_id, "MH Daily Receiver activo. Envíame un archivo .json como documento para procesarlo.")
            return
        if text == "/help":
            self._safe_reply(chat_id, "Envía un documento con extensión .json que cumpla el esquema de mh_daily_ingest. No se aceptan URLs ni otros formatos.")
            return
        if text == "/status":
            self._safe_reply(chat_id, self.status_text())
            return
        if text.startswith("/"):
            self._safe_reply(chat_id, "Comando no soportado. Usa /start, /status o /help.")
            return

        document = message.get("document")
        if not document:
            self._safe_reply(chat_id, "Envía el paquete como archivo .json adjunto, no como texto ni URL.")
            return
        self.handle_document(chat_id, document)

    def status_text(self) -> str:
        return "\n".join([
            "MH Telegram Receiver activo.",
            f"Inicio: {self.stats.started_at}",
            f"Paquetes procesados: {self.stats.processed}",
            f"Paquetes fallidos: {self.stats.failed}",
            f"Último resultado: {self.stats.last_result}",
        ])

    def handle_document(self, chat_id: int, document: dict[str, Any]) -> None:
        original_name = str(document.get("file_name") or "paquete.json")
        local_path: Path | None = None
        try:
            if not original_name.lower().endswith(".json"):
                raise ReceiverError("Solo se aceptan archivos con extensión .json.")
            file_size = int(document.get("file_size") or 0)
            if file_size and file_size > self.config.max_json_bytes:
                raise ReceiverError(f"El archivo supera el límite de {self.config.max_json_bytes} bytes.")
            file_id = str(document.get("file_id") or "")
            if not file_id:
                raise ReceiverError("El documento no incluye file_id.")

            local_name = safe_filename(original_name)
            local_path = unique_path(self.config.inbox_dir, local_name)
            telegram_file_path = self.client.get_file_path(file_id)
            content = self.client.download_file(telegram_file_path, self.config.max_json_bytes)
            atomic_write_bytes(local_path, content)

            ingest_result = self.run_ingest(local_path)
            destination = unique_path(self.config.processed_dir, local_path.name)
            shutil.move(str(local_path), str(destination))
            self.stats.processed += 1
            self.stats.last_result = f"OK: {destination.name}"
            self._safe_reply(chat_id, self.success_message(original_name, ingest_result))
        except Exception as exc:
            self.stats.failed += 1
            self.stats.last_result = f"ERROR: {exc}"
            self.logger.exception("Package failed: %s", original_name)
            if local_path and local_path.exists():
                destination = unique_path(self.config.failed_dir, local_path.name)
                shutil.move(str(local_path), str(destination))
            self._safe_reply(chat_id, self.error_message(original_name, exc))

    def run_ingest(self, json_path: Path) -> dict[str, Any]:
        command = [
            sys.executable,
            str(self.config.ingest_script),
            str(json_path),
            "--output-dir",
            str(self.config.ingest_output_dir),
        ]
        try:
            completed = subprocess.run(
                command,
                cwd=str(self.config.root),
                capture_output=True,
                text=True,
                timeout=INGEST_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ReceiverError("Timeout ejecutando mh_daily_ingest.") from exc

        stdout = completed.stdout.strip()
        stderr = completed.stderr.strip()
        if completed.returncode != 0:
            raise ReceiverError(f"mh_daily_ingest falló con código {completed.returncode}: {stderr or stdout}")

        folder = self.extract_output_folder(stdout)
        files_count = self.extract_files_count(stdout)
        warnings = self.extract_warnings(stdout)
        return {"stdout": stdout, "stderr": stderr, "folder": folder, "files_count": files_count, "warnings": warnings}

    @staticmethod
    def extract_output_folder(stdout: str) -> str:
        for line in stdout.splitlines():
            if line.startswith("Carpeta:"):
                return line.split(":", 1)[1].strip()
        return "No detectada en stdout."

    @staticmethod
    def extract_files_count(stdout: str) -> str:
        for line in stdout.splitlines():
            if line.startswith("Archivos creados:"):
                return line.split(":", 1)[1].strip()
        return "No detectado."

    @staticmethod
    def extract_warnings(stdout: str) -> list[str]:
        lines = stdout.splitlines()
        if "Advertencias:" not in lines:
            return []
        index = lines.index("Advertencias:") + 1
        return [line[2:] for line in lines[index:] if line.startswith("- ")]

    @staticmethod
    def success_message(original_name: str, result: dict[str, Any]) -> str:
        warnings = result["warnings"] or ["Sin advertencias."]
        return "\n".join([
            "✅ Paquete procesado.",
            f"Paquete recibido: {original_name}",
            "Validación: correcta.",
            f"Carpeta creada: {result['folder']}",
            f"Archivos generados: {result['files_count']}",
            "Advertencias:",
            *[f"- {warning}" for warning in warnings],
        ])

    @staticmethod
    def error_message(original_name: str, exc: Exception) -> str:
        return "\n".join([
            "❌ No se pudo procesar el paquete.",
            f"Paquete recibido: {original_name}",
            f"Error: {exc}",
        ])

    def _safe_reply(self, chat_id: int, text: str) -> None:
        try:
            self.client.send_message(chat_id, text)
        except ReceiverError as exc:
            self.logger.warning("Could not send Telegram reply: %s", exc)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Receptor privado de JSON por Telegram para MH Daily Content Pipeline.")
    parser.add_argument("--once", action="store_true", help="Inicializa y sale; útil para comprobar configuración.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        config = load_config_from_env()
        receiver = TelegramReceiver(config)
        print("MH Telegram Receiver activo. Token cargado de forma segura.")
        if args.once:
            return 0
        receiver.run_forever()
    except KeyboardInterrupt:
        print("MH Telegram Receiver detenido.")
        return 0
    except ReceiverError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
