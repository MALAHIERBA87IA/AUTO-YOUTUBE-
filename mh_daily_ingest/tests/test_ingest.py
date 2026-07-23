import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mh_daily_ingest


class IngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.output = self.root / "output"
        self.package = {
            "schema_version": "1.0",
            "date": "2026-07-24",
            "title": "Título de la lección",
            "slug": "titulo-de-la-leccion",
            "project": "ESCUELA_MH_AI",
            "status": "review",
            "source": {"title": "Nombre", "url": "https://ejemplo.com"},
            "lesson_markdown": "# Título\n\nContenido completo.",
            "voice_script": "Texto completo para la voz en off.",
            "scenes": [{"id": 1, "start": "00:00", "end": "00:05"}],
            "subtitles_srt": "1\n00:00:00,000 --> 00:00:05,000\nTexto.",
            "social": {"hook": "Hook", "copy": "Copy", "cta": "CTA"},
            "tags": ["escuela-mh"],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def write_package(self, data=None, name="paquete.json"):
        path = self.root / name
        path.write_text(json.dumps(data if data is not None else self.package), encoding="utf-8")
        return path

    def test_paquete_valido_crea_archivos(self):
        path = self.write_package()
        work_dir, created, warnings = mh_daily_ingest.ingest(path, str(self.output))

        self.assertTrue(work_dir.is_dir())
        self.assertEqual(warnings, [])
        self.assertEqual(
            set(created),
            {
                "01_leccion.md",
                "02_guion_voz.txt",
                "03_escenas.json",
                "04_subtitulos.srt",
                "05_social.json",
                "metadata.json",
                "ingest_report.txt",
            },
        )
        self.assertEqual((work_dir / "01_leccion.md").read_text(encoding="utf-8"), self.package["lesson_markdown"])

    def test_json_roto_es_rechazado(self):
        path = self.root / "roto.json"
        path.write_text('{"schema_version": ', encoding="utf-8")

        with self.assertRaises(mh_daily_ingest.ValidationError):
            mh_daily_ingest.ingest(path, str(self.output))

    def test_campo_obligatorio_faltante(self):
        data = dict(self.package)
        del data["voice_script"]
        path = self.write_package(data)

        with self.assertRaisesRegex(mh_daily_ingest.ValidationError, "voice_script"):
            mh_daily_ingest.ingest(path, str(self.output))

    def test_slug_con_caracteres_peligrosos_se_sanitiza(self):
        data = dict(self.package)
        data["slug"] = "../Mi Slug Peligroso///"
        path = self.write_package(data)

        work_dir, _, warnings = mh_daily_ingest.ingest(path, str(self.output))

        self.assertEqual(work_dir.name, "2026-07-24_mi-slug-peligroso")
        self.assertTrue(any("Slug sanitizado" in warning for warning in warnings))
        self.assertTrue(work_dir.resolve().is_relative_to(self.output.resolve()))

    def test_carpeta_existente_crea_variante(self):
        path = self.write_package()
        first_dir, _, _ = mh_daily_ingest.ingest(path, str(self.output))
        second_dir, _, _ = mh_daily_ingest.ingest(path, str(self.output))

        self.assertNotEqual(first_dir, second_dir)
        self.assertTrue(second_dir.name.endswith("_v2"))
        self.assertTrue((first_dir / "metadata.json").exists())

    def test_lista_de_escenas_vacia_genera_advertencia(self):
        data = dict(self.package)
        data["scenes"] = []
        path = self.write_package(data)

        work_dir, _, warnings = mh_daily_ingest.ingest(path, str(self.output))

        self.assertTrue(work_dir.exists())
        self.assertTrue(any("escenas está vacía" in warning for warning in warnings))
        self.assertEqual(json.loads((work_dir / "03_escenas.json").read_text(encoding="utf-8")), [])

    def test_error_de_escritura_deja_explicacion(self):
        path = self.write_package()

        original_atomic_write = mh_daily_ingest.atomic_write_text

        def fail_on_voice(target, content):
            if target.name == "02_guion_voz.txt":
                raise OSError("fallo simulado")
            return original_atomic_write(target, content)

        with mock.patch.object(mh_daily_ingest, "atomic_write_text", side_effect=fail_on_voice):
            with self.assertRaises(mh_daily_ingest.IngestError):
                mh_daily_ingest.ingest(path, str(self.output))

        work_dir = self.output / "2026-07-24_titulo-de-la-leccion"
        self.assertTrue((work_dir / "INGEST_ERROR.txt").exists())


if __name__ == "__main__":
    unittest.main()
