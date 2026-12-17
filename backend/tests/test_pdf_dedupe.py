from __future__ import annotations

import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main as main_module
from app.pdf_content_index import sha256_bytes


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_A = PROJECT_ROOT / "data" / "이레.pdf"
SAMPLE_B = PROJECT_ROOT / "data" / "아미.pdf"


class PdfDedupeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        root = Path(self._tmpdir.name)
        self.originals = root / "originals"
        self.zips = root / "zips"
        self.rendered = root / "rendered"
        self.results = root / "results"
        for path in (self.originals, self.zips, self.rendered, self.results):
            path.mkdir(parents=True, exist_ok=True)
        self._patches = [
            patch.object(main_module, "OriginalsPath", self.originals),
            patch.object(main_module, "ZipUploadsPath", self.zips),
            patch.object(main_module, "RenderedPath", self.rendered),
            patch.object(main_module, "ResultsPath", self.results),
        ]
        for item in self._patches:
            item.start()
        self.client = TestClient(main_module.app)

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()
        self._tmpdir.cleanup()

    def test_duplicate_content_is_skipped_even_with_different_filename(self) -> None:
        payload = SAMPLE_A.read_bytes()
        first = self.client.post(
            "/api/pdfs",
            files=[("files", ("이레.pdf", payload, "application/pdf"))],
        )
        self.assertEqual(first.status_code, 200)
        first_body = first.json()
        self.assertEqual(len(first_body["files"]), 1)
        self.assertEqual(first_body["duplicates"], [])
        existing_id = first_body["files"][0]["id"]

        second = self.client.post(
            "/api/pdfs",
            files=[("files", ("이레-copy.pdf", payload, "application/pdf"))],
        )
        self.assertEqual(second.status_code, 200)
        second_body = second.json()
        self.assertEqual(second_body["files"], [])
        self.assertEqual(len(second_body["duplicates"]), 1)
        self.assertEqual(second_body["duplicates"][0]["existing_id"], existing_id)
        self.assertEqual(second_body["duplicates"][0]["content_sha256"], sha256_bytes(payload))
        self.assertEqual(len(list(self.originals.glob("*__*.pdf"))), 1)

    def test_different_content_uploads_normally(self) -> None:
        first = self.client.post(
            "/api/pdfs",
            files=[("files", ("이레.pdf", SAMPLE_A.read_bytes(), "application/pdf"))],
        )
        second = self.client.post(
            "/api/pdfs",
            files=[("files", ("아미.pdf", SAMPLE_B.read_bytes(), "application/pdf"))],
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(len(first.json()["files"]), 1)
        self.assertEqual(len(second.json()["files"]), 1)
        self.assertEqual(len(list(self.originals.glob("*__*.pdf"))), 2)

    def test_zip_member_duplicate_does_not_recreate_pdf(self) -> None:
        payload = SAMPLE_A.read_bytes()
        seed = self.client.post(
            "/api/pdfs",
            files=[("files", ("이레.pdf", payload, "application/pdf"))],
        )
        self.assertEqual(seed.status_code, 200)

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("nested/이레.pdf", payload)
            archive.writestr("아미.pdf", SAMPLE_B.read_bytes())

        response = self.client.post(
            "/api/pdfs",
            files=[("files", ("batch.zip", buffer.getvalue(), "application/zip"))],
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body["files"]), 1)
        self.assertEqual(body["files"][0]["filename"], "아미.pdf")
        self.assertEqual(len(body["duplicates"]), 1)
        self.assertIn("이레.pdf", body["duplicates"][0]["filename"])
        self.assertEqual(len(list(self.originals.glob("*__*.pdf"))), 2)


if __name__ == "__main__":
    unittest.main()
