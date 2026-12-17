from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.ocr import OCRResultsPath
from app.ocr_batch import run_documents_ocr, sync_document_status_from_existing


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_PDF = PROJECT_ROOT / "data" / "이레.pdf"


def _existing_ocr_hashes() -> dict[str, bytes]:
    if not OCRResultsPath.exists():
        return {}
    return {
        str(path.relative_to(OCRResultsPath)): hashlib.sha256(path.read_bytes()).digest()
        for path in OCRResultsPath.rglob("*.json")
    }


class OCRBatchTests(unittest.TestCase):
    def test_batch_skips_success_continues_after_failure_and_preserves_old_results(self) -> None:
        before = _existing_ocr_hashes()
        with tempfile.TemporaryDirectory() as temporary:
            pdf_a = Path(temporary) / "a.pdf"
            pdf_b = Path(temporary) / "b.pdf"
            pdf_c = Path(temporary) / "c.pdf"
            payload = SAMPLE_PDF.read_bytes()
            pdf_a.write_bytes(payload)
            pdf_b.write_bytes(payload)
            pdf_c.write_bytes(payload)

            documents = [
                ("11111111-1111-1111-1111-111111111111", "공급A.pdf", pdf_a),
                ("22222222-2222-2222-2222-222222222222", "공급B.pdf", pdf_b),
                ("33333333-3333-3333-3333-333333333333", "공급C.pdf", pdf_c),
            ]

            def fake_run_ocr_batch(*, run_id, documents, dpis, source):
                document_id, filename, _ = documents[0]
                if filename == "공급B.pdf":
                    raise RuntimeError("forced failure")
                return {
                    "run_id": run_id,
                    "source": source,
                    "documents": [
                        {
                            "document_id": document_id,
                            "filename": filename,
                            "page_count": 1,
                            "dpis": [
                                {
                                    "dpi": dpis[0],
                                    "pages": [
                                        {
                                            "page": 1,
                                            "item_count": 3,
                                            "elapsed_ms": 1,
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                }

            with patch("app.ocr_batch.run_ocr_batch", side_effect=fake_run_ocr_batch):
                first = run_documents_ocr(documents=documents, dpi=200, source="rendered")
                second = run_documents_ocr(documents=documents, dpi=200, source="rendered")

            self.assertEqual(first["summary"]["success"], 2)
            self.assertEqual(first["summary"]["failed"], 1)
            self.assertEqual(first["summary"]["skipped"], 0)
            self.assertEqual(
                {item["filename"]: item["status"] for item in first["documents"]},
                {"공급A.pdf": "success", "공급B.pdf": "failed", "공급C.pdf": "success"},
            )
            self.assertTrue(
                all(item["supplier_status"] == "uncertain" for item in first["documents"])
            )

            self.assertEqual(second["summary"]["skipped"], 2)
            self.assertEqual(second["summary"]["failed"], 1)
            self.assertEqual(second["summary"]["success"], 0)

            after = _existing_ocr_hashes()
            for relative, digest in before.items():
                self.assertEqual(after.get(relative), digest)

    def test_sync_marks_existing_success_without_rerun(self) -> None:
        # Use a real stored OCR document if present; otherwise skip.
        banana = PROJECT_ROOT / "backend" / "storage" / "results" / "ocr" / "40d2e45b-c291-4dcd-8b8c-89929e0e5970" / "manifest.json"
        if not banana.is_file():
            self.skipTest("existing OCR sample unavailable")
        record = sync_document_status_from_existing(
            document_id="57b0b872-10ce-4c1e-af92-e64cd6d61600",
            filename="블랙바나나.pdf",
            dpi=200,
            source="rendered",
        )
        self.assertEqual(record["status"], "success")
        self.assertEqual(record["supplier_status"], "uncertain")
        self.assertEqual(record["last_run_id"], "40d2e45b-c291-4dcd-8b8c-89929e0e5970")

    def test_single_ocr_run_endpoint_still_works(self) -> None:
        client = TestClient(app)
        # Keep the existing single-run API contract without executing PaddleOCR.
        with patch("app.main.run_ocr_batch") as mocked:
            mocked.return_value = {
                "run_id": "00000000-0000-0000-0000-000000000099",
                "documents": [],
            }
            # Need a real uploaded PDF id from originals.
            originals = list(
                (PROJECT_ROOT / "backend" / "storage" / "originals").glob("*__*.pdf")
            )
            if not originals:
                self.skipTest("no originals available")
            document_id = originals[0].name.split("__", 1)[0]
            response = client.post(
                "/api/ocr/run",
                json={
                    "document_ids": [document_id],
                    "dpis": [200],
                    "source": "rendered",
                },
            )
            self.assertEqual(response.status_code, 200)
            mocked.assert_called_once()
            self.assertEqual(response.json()["run_id"], "00000000-0000-0000-0000-000000000099")

    def test_batch_status_endpoint(self) -> None:
        client = TestClient(app)
        response = client.get("/api/ocr/status?dpi=200&source=rendered")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertIn("summary", body)
        self.assertIn("documents", body)
        self.assertEqual(body["summary"]["total"], len(body["documents"]))


if __name__ == "__main__":
    unittest.main()
