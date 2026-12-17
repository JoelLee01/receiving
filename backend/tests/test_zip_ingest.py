from __future__ import annotations

import io
import unittest
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.zip_ingest import ZipIngestError, extract_pdf_members


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_PDFS = [
    PROJECT_ROOT / "data" / "럭키룸.pdf",
    PROJECT_ROOT / "data" / "이레.pdf",
]


class ZipIngestTests(unittest.TestCase):
    def test_extracts_pdfs_and_skips_other_files(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("notes.txt", "ignore me")
            archive.writestr("folder/이레.pdf", SAMPLE_PDFS[1].read_bytes())
            archive.writestr("럭키룸.pdf", SAMPLE_PDFS[0].read_bytes())

        members = extract_pdf_members(buffer.getvalue())
        names = [name for name, _ in members]
        self.assertEqual(names, ["이레.pdf", "럭키룸.pdf"])
        self.assertTrue(all(payload.startswith(b"%PDF-") for _, payload in members))

    def test_rejects_empty_or_non_pdf_zip(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("readme.txt", "no pdf")
        with self.assertRaises(ZipIngestError):
            extract_pdf_members(buffer.getvalue())

    def test_upload_api_accepts_zip_and_keeps_existing_pdf_upload(self) -> None:
        client = TestClient(app)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("럭키룸.pdf", SAMPLE_PDFS[0].read_bytes())
            archive.writestr("이레.pdf", SAMPLE_PDFS[1].read_bytes())

        zip_response = client.post(
            "/api/pdfs",
            files=[
                (
                    "files",
                    (
                        "batch.zip",
                        buffer.getvalue(),
                        "application/zip",
                    ),
                )
            ],
        )
        self.assertEqual(zip_response.status_code, 200)
        zip_payload = zip_response.json()
        self.assertEqual(len(zip_payload["files"]), 2)
        self.assertEqual(zip_payload["errors"], [])
        self.assertEqual(
            {item["filename"] for item in zip_payload["files"]},
            {"럭키룸.pdf", "이레.pdf"},
        )

        pdf_response = client.post(
            "/api/pdfs",
            files=[
                (
                    "files",
                    (
                        "이레.pdf",
                        SAMPLE_PDFS[1].read_bytes(),
                        "application/pdf",
                    ),
                )
            ],
        )
        self.assertEqual(pdf_response.status_code, 200)
        # Same content as ZIP member — server skips re-store (content-hash dedupe).
        body = pdf_response.json()
        self.assertEqual(body["files"], [])
        self.assertEqual(len(body["duplicates"]), 1)
        self.assertIn("이레.pdf", body["duplicates"][0]["existing_filename"])


if __name__ == "__main__":
    unittest.main()
