import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mh_telegram_receiver as receiver_mod


class FakeClient:
    def __init__(self):
        self.messages = []
        self.file_path = "documents/package.json"
        self.content = b'{"schema_version":"1.0"}'
        self.raise_download = None
        self.raise_send = None

    def send_message(self, chat_id, text):
        if self.raise_send:
            raise self.raise_send
        self.messages.append((chat_id, text))

    def get_file_path(self, file_id):
        return self.file_path

    def download_file(self, file_path, max_bytes):
        if self.raise_download:
            raise self.raise_download
        return self.content


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "mh_daily_ingest").mkdir()
        self.ingest_script = self.root / "mh_daily_ingest" / "mh_daily_ingest.py"
        self.ingest_script.write_text("print('stub')\n", encoding="utf-8")
        self.config = receiver_mod.ReceiverConfig(
            token="123456:SECRET_TOKEN_VALUE",
            allowed_user_id=42,
            root=self.root,
            max_json_bytes=50,
        )
        self.client = FakeClient()
        self.logger = mock.Mock()
        self.receiver = receiver_mod.TelegramReceiver(self.config, client=self.client, logger=self.logger)

    def tearDown(self):
        self.tmp.cleanup()

    def update(self, user_id=42, text=None, document=None):
        message = {"chat": {"id": 100}, "from": {"id": user_id}}
        if text is not None:
            message["text"] = text
        if document is not None:
            message["document"] = document
        return {"update_id": 1, "message": message}

    def document(self, name="paquete.json", size=20):
        return {"file_name": name, "file_size": size, "file_id": "file-1"}

    def test_usuario_autorizado_start(self):
        self.receiver.handle_update(self.update(text="/start"))
        self.assertIn("MH Daily Receiver activo", self.client.messages[-1][1])

    def test_usuario_no_autorizado(self):
        self.receiver.handle_update(self.update(user_id=99, text="/start"))
        self.assertEqual(self.client.messages[-1][1], "No autorizado.")

    def test_archivo_json_valido(self):
        with mock.patch.object(self.receiver, "run_ingest", return_value={"folder": "out", "files_count": "7", "warnings": []}):
            self.receiver.handle_update(self.update(document=self.document()))
        self.assertEqual(self.receiver.stats.processed, 1)
        self.assertIn("✅ Paquete procesado", self.client.messages[-1][1])

    def test_archivo_extension_incorrecta(self):
        self.receiver.handle_update(self.update(document=self.document("paquete.txt")))
        self.assertEqual(self.receiver.stats.failed, 1)
        self.assertIn("Solo se aceptan", self.client.messages[-1][1])

    def test_archivo_demasiado_grande(self):
        self.receiver.handle_update(self.update(document=self.document(size=999)))
        self.assertEqual(self.receiver.stats.failed, 1)
        self.assertIn("supera el límite", self.client.messages[-1][1])

    def test_nombre_con_caracteres_peligrosos(self):
        with mock.patch.object(self.receiver, "run_ingest", return_value={"folder": "out", "files_count": "7", "warnings": []}):
            self.receiver.handle_update(self.update(document=self.document("../paquete malo.json")))
        processed = list(self.config.processed_dir.glob("*.json"))
        self.assertEqual(len(processed), 1)
        self.assertEqual(processed[0].name, "paquete_malo.json")

    def test_error_de_descarga(self):
        self.client.raise_download = receiver_mod.ReceiverError("descarga falló")
        self.receiver.handle_update(self.update(document=self.document()))
        self.assertEqual(self.receiver.stats.failed, 1)
        self.assertIn("descarga falló", self.client.messages[-1][1])

    def test_error_de_telegram_al_responder_no_rompe(self):
        self.client.raise_send = receiver_mod.ReceiverError("Telegram caído")
        self.receiver.handle_update(self.update(text="/status"))
        self.logger.warning.assert_called()

    def test_timeout_del_ingest(self):
        with mock.patch("mh_telegram_receiver.subprocess.run", side_effect=subprocess.TimeoutExpired(cmd=["python"], timeout=60)):
            with self.assertRaisesRegex(receiver_mod.ReceiverError, "Timeout"):
                self.receiver.run_ingest(self.root / "x.json")

    def test_ingest_exitoso(self):
        completed = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="Ingest completado correctamente.\nCarpeta: /tmp/out\nArchivos creados: 7\n",
            stderr="",
        )
        with mock.patch("mh_telegram_receiver.subprocess.run", return_value=completed) as run_mock:
            result = self.receiver.run_ingest(self.root / "x.json")
        self.assertEqual(result["folder"], "/tmp/out")
        self.assertEqual(result["files_count"], "7")
        self.assertFalse(run_mock.call_args.kwargs.get("shell", False))

    def test_ingest_fallido(self):
        completed = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="ERROR: inválido")
        with mock.patch("mh_telegram_receiver.subprocess.run", return_value=completed):
            with self.assertRaisesRegex(receiver_mod.ReceiverError, "código 1"):
                self.receiver.run_ingest(self.root / "x.json")

    def test_archivo_movido_a_processed(self):
        with mock.patch.object(self.receiver, "run_ingest", return_value={"folder": "out", "files_count": "7", "warnings": []}):
            self.receiver.handle_update(self.update(document=self.document("ok.json")))
        self.assertTrue((self.config.processed_dir / "ok.json").exists())

    def test_archivo_movido_a_failed(self):
        with mock.patch.object(self.receiver, "run_ingest", side_effect=receiver_mod.ReceiverError("ingest falló")):
            self.receiver.handle_update(self.update(document=self.document("bad.json")))
        self.assertTrue((self.config.failed_dir / "bad.json").exists())

    def test_token_ausente(self):
        with mock.patch.dict(os.environ, {"TELEGRAM_ALLOWED_USER_ID": "42"}, clear=True):
            with self.assertRaisesRegex(receiver_mod.ReceiverError, "TELEGRAM_BOT_TOKEN"):
                receiver_mod.load_config_from_env()

    def test_id_autorizado_ausente(self):
        with mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "123:abc"}, clear=True):
            with self.assertRaisesRegex(receiver_mod.ReceiverError, "TELEGRAM_ALLOWED_USER_ID"):
                receiver_mod.load_config_from_env()


if __name__ == "__main__":
    unittest.main()
