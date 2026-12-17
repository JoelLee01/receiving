from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import pymupdf
from fastapi.testclient import TestClient

from app import main as main_module
from app import ocr as ocr_module
from app import ocr_batch as ocr_batch_module
from app import ocr_review as ocr_review_module
from app import ocr_structure as ocr_structure_module
from app import product_field_memory as memory_module
from app import supplier_alias as alias_module
from app import vault_purge as vault_module


def _make_pdf(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    payload = doc.tobytes()
    doc.close()
    return payload


class VaultPurgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        root = Path(self._tmpdir.name)
        self.originals = root / "originals"
        self.zips = root / "zips"
        self.rendered = root / "rendered"
        self.preprocessed = root / "preprocessed"
        self.backend = root / "backend"
        self.ocr_results = root / "ocr"
        self.ocr_edits = root / "ocr-edits"
        self.ocr_status = root / "ocr-status"
        self.ocr_reviews = root / "ocr-reviews"
        self.ocr_structures = root / "ocr-structures"
        self.alias_path = root / "supplier-aliases"
        self.memory_path = root / "product-field-memory"
        pipelines = self.backend / "storage" / "results" / "auto-pipelines"
        exports = self.backend / "storage" / "results" / "exports" / "exp-1"

        for path in (
            self.originals,
            self.zips,
            self.rendered,
            self.preprocessed,
            self.ocr_results,
            self.ocr_edits,
            self.ocr_status,
            self.ocr_reviews,
            self.ocr_structures,
            self.alias_path,
            self.memory_path,
            self.backend / "storage" / "orders",
            pipelines,
            exports,
        ):
            path.mkdir(parents=True, exist_ok=True)

        (self.backend / "storage" / "orders" / "keep.xlsx").write_bytes(b"order")
        (self.alias_path / "aliases.json").write_text('{"entries":[{"id":"1"}]}', encoding="utf-8")
        (self.memory_path / "memory.json").write_text('{"rows":1}', encoding="utf-8")
        (pipelines / "pipe.json").write_text('{"pipeline_id":"pipe"}', encoding="utf-8")
        (exports / "입고엑셀.csv").write_text("바코드번호,입고수량\n", encoding="utf-8-sig")

        self._patches = [
            patch.object(main_module, "OriginalsPath", self.originals),
            patch.object(main_module, "ZipUploadsPath", self.zips),
            patch.object(main_module, "RenderedPath", self.rendered),
            patch.object(main_module, "ResultsPath", self.preprocessed),
            patch.object(main_module, "BackendPath", self.backend),
            patch.object(ocr_module, "OCRResultsPath", self.ocr_results),
            patch.object(ocr_module, "OCREditsPath", self.ocr_edits),
            patch.object(ocr_batch_module, "OCRStatusPath", self.ocr_status),
            patch.object(main_module, "OCRStatusPath", self.ocr_status),
            patch.object(ocr_review_module, "OCRReviewsPath", self.ocr_reviews),
            patch.object(ocr_structure_module, "OCRStructuresPath", self.ocr_structures),
            patch.object(vault_module, "OCRStatusPath", self.ocr_status),
            patch.object(vault_module, "OCRReviewsPath", self.ocr_reviews),
            patch.object(vault_module, "OCRStructuresPath", self.ocr_structures),
            patch.object(alias_module, "AliasPath", self.alias_path),
            patch.object(memory_module, "MemoryPath", self.memory_path),
        ]
        for item in self._patches:
            item.start()
        self.client = TestClient(main_module.app)

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()
        self._tmpdir.cleanup()

    def test_single_delete_removes_pdf_and_ocr_status_keeps_shared_learning(self) -> None:
        payload = _make_pdf(f"single-{uuid.uuid4()}")
        upload = self.client.post(
            "/api/pdfs",
            files=[("files", ("테스트A.pdf", payload, "application/pdf"))],
        )
        self.assertEqual(upload.status_code, 200)
        doc_id = upload.json()["files"][0]["id"]
        (self.ocr_status / f"{doc_id}.json").write_text(
            json.dumps({"document_id": doc_id, "status": "success"}),
            encoding="utf-8",
        )
        (self.ocr_reviews / f"{doc_id}.json").write_text(
            json.dumps({"document_id": doc_id}),
            encoding="utf-8",
        )
        alias_before = (self.alias_path / "aliases.json").read_text(encoding="utf-8")
        memory_before = (self.memory_path / "memory.json").read_text(encoding="utf-8")

        deleted = self.client.delete(f"/api/pdfs/{doc_id}")
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(list(self.originals.glob("*__*.pdf")), [])
        self.assertFalse((self.ocr_status / f"{doc_id}.json").is_file())
        # Existing single-delete API does not remove review sidecar.
        self.assertTrue((self.ocr_reviews / f"{doc_id}.json").is_file())
        self.assertEqual((self.alias_path / "aliases.json").read_text(encoding="utf-8"), alias_before)
        self.assertEqual((self.memory_path / "memory.json").read_text(encoding="utf-8"), memory_before)

    def test_purge_all_clears_vault_preserves_history_allows_reupload(self) -> None:
        payloads = [
            _make_pdf(f"vault-one-{uuid.uuid4()}"),
            _make_pdf(f"vault-two-{uuid.uuid4()}"),
        ]
        for idx, payload in enumerate(payloads):
            response = self.client.post(
                "/api/pdfs",
                files=[("files", (f"장끼{idx}.pdf", payload, "application/pdf"))],
            )
            self.assertEqual(response.status_code, 200)
            doc_id = response.json()["files"][0]["id"]
            (self.ocr_status / f"{doc_id}.json").write_text("{}", encoding="utf-8")
            (self.ocr_reviews / f"{doc_id}.json").write_text("{}", encoding="utf-8")
            structure_id = str(uuid.uuid4())
            (self.ocr_structures / f"{structure_id}.json").write_text(
                json.dumps({"structure_id": structure_id, "document_id": doc_id}),
                encoding="utf-8",
            )
            (self.ocr_structures / structure_id / doc_id).mkdir(parents=True, exist_ok=True)

        (self.zips / f"{uuid.uuid4()}__batch.zip").write_bytes(b"PK\x03\x04fake")

        preview = self.client.get("/api/pdfs/purge-preview")
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.json()["document_count"], 2)

        denied = self.client.post("/api/pdfs/purge-all", json={"confirm": False})
        self.assertEqual(denied.status_code, 400)

        purged = self.client.post("/api/pdfs/purge-all", json={"confirm": True})
        self.assertEqual(purged.status_code, 200)
        result = purged.json()
        self.assertTrue(result["ok"])
        self.assertEqual(result["remaining_document_count"], 0)
        self.assertEqual(list(self.originals.glob("*__*.pdf")), [])
        self.assertEqual(list(self.zips.glob("*.zip")), [])
        self.assertEqual(list(self.ocr_reviews.glob("*.json")), [])
        self.assertEqual(list(self.ocr_status.glob("*.json")), [])
        self.assertEqual(list(self.ocr_structures.glob("*.json")), [])
        self.assertEqual(
            (self.alias_path / "aliases.json").read_text(encoding="utf-8"),
            '{"entries":[{"id":"1"}]}',
        )
        self.assertEqual(
            (self.memory_path / "memory.json").read_text(encoding="utf-8"),
            '{"rows":1}',
        )
        self.assertTrue(
            (self.backend / "storage" / "results" / "auto-pipelines" / "pipe.json").is_file()
        )
        self.assertTrue(
            (self.backend / "storage" / "results" / "exports" / "exp-1" / "입고엑셀.csv").is_file()
        )
        self.assertTrue(result["preserved_paths"]["orders"])
        self.assertTrue(result["preserved_paths"]["auto_pipelines"])
        self.assertTrue(result["preserved_paths"]["exports"])

        again = self.client.post(
            "/api/pdfs",
            files=[("files", ("장끼0.pdf", payloads[0], "application/pdf"))],
        )
        self.assertEqual(again.status_code, 200)
        self.assertEqual(len(again.json()["files"]), 1)
        self.assertEqual(again.json()["duplicates"], [])


if __name__ == "__main__":
    unittest.main()
