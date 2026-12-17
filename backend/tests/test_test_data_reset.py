from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main as main_module
from app import ocr as ocr_module
from app import ocr_batch as ocr_batch_module
from app import ocr_review as ocr_review_module
from app import ocr_structure as ocr_structure_module
from app import learning_store as learning_module
from app import product_field_memory as memory_module
from app import supplier_alias as alias_module
from app import test_data_reset as reset_module
from app import vault_purge as vault_module


class TestDataResetTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        root = Path(self._tmpdir.name)
        self.originals = root / "originals"
        self.zips = root / "zips"
        self.rendered = root / "rendered"
        self.preprocessed = root / "preprocessed"
        self.backend = root / "backend"
        storage = self.backend / "storage"
        self.orders = storage / "orders" / "originals"
        self.alias = storage / "learning" / "supplier-aliases"
        self.memory = storage / "learning" / "product-field-memory"
        self.legacy_alias = storage / "results" / "supplier-aliases"
        self.legacy_memory = storage / "results" / "product-field-memory"
        self.pipelines = storage / "results" / "auto-pipelines"
        self.exports = storage / "results" / "exports" / "e1"
        self.ocr_results = root / "ocr"
        self.ocr_edits = root / "ocr-edits"
        self.ocr_status = root / "ocr-status"
        self.ocr_reviews = root / "ocr-reviews"
        self.ocr_structures = root / "ocr-structures"

        for path in (
            self.originals,
            self.zips,
            self.rendered,
            self.preprocessed,
            self.orders,
            self.alias,
            self.memory,
            self.legacy_alias,
            self.legacy_memory,
            self.pipelines,
            self.exports,
            self.ocr_results,
            self.ocr_edits,
            self.ocr_status,
            self.ocr_reviews,
            self.ocr_structures,
            storage / "orders" / "index",
        ):
            path.mkdir(parents=True, exist_ok=True)

        (self.originals / "doc1__sample.pdf").write_bytes(b"%PDF-1.4")
        (self.orders / "ord1__order.xlsx").write_bytes(b"order")
        (self.pipelines / "p1.json").write_text("{}", encoding="utf-8")
        (self.exports / "완료엑셀.xlsx").write_bytes(b"xlsx")
        (self.alias / "aliases.json").write_text('{"entries":[{"id":"a"}]}', encoding="utf-8")
        (self.memory / "memory.json").write_text('{"rows":1}', encoding="utf-8")
        (self.memory / "option-rules.json").write_text('{"rules":[{"id":"r1"}]}', encoding="utf-8")

        self._patches = [
            patch.object(main_module, "OriginalsPath", self.originals),
            patch.object(main_module, "ZipUploadsPath", self.zips),
            patch.object(main_module, "RenderedPath", self.rendered),
            patch.object(main_module, "ResultsPath", self.preprocessed),
            patch.object(main_module, "BackendPath", self.backend),
            patch.object(reset_module, "BackendPath", self.backend),
            patch.object(reset_module, "StoragePath", storage),
            patch.object(learning_module, "BackendPath", self.backend),
            patch.object(learning_module, "StoragePath", storage),
            patch.object(learning_module, "LearningPath", storage / "learning"),
            patch.object(learning_module, "LearningAliasPath", self.alias),
            patch.object(learning_module, "LearningMemoryPath", self.memory),
            patch.object(ocr_module, "OCRResultsPath", self.ocr_results),
            patch.object(ocr_module, "OCREditsPath", self.ocr_edits),
            patch.object(ocr_batch_module, "OCRStatusPath", self.ocr_status),
            patch.object(main_module, "OCRStatusPath", self.ocr_status),
            patch.object(ocr_review_module, "OCRReviewsPath", self.ocr_reviews),
            patch.object(ocr_structure_module, "OCRStructuresPath", self.ocr_structures),
            patch.object(vault_module, "OCRStatusPath", self.ocr_status),
            patch.object(vault_module, "OCRReviewsPath", self.ocr_reviews),
            patch.object(vault_module, "OCRStructuresPath", self.ocr_structures),
            patch.object(alias_module, "AliasPath", self.alias),
            patch.object(alias_module, "AliasIndexPath", self.alias / "aliases.json"),
            patch.object(memory_module, "MemoryPath", self.memory),
            patch.object(memory_module, "MemoryIndexPath", self.memory / "memory.json"),
        ]
        for item in self._patches:
            item.start()
        self.client = TestClient(main_module.app)

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()
        self._tmpdir.cleanup()

    def test_preview_and_reset_preserve_learning(self) -> None:
        preview = self.client.get("/api/system/test-reset/preview")
        self.assertEqual(preview.status_code, 200)
        body = preview.json()
        self.assertGreaterEqual(body["document_count"], 1)
        self.assertTrue(any("발주" in item for item in body["will_delete"]))
        self.assertTrue(any("alias" in item.lower() or "거래처" in item for item in body["will_preserve"]))

        result = self.client.post("/api/system/test-reset", json={"confirm": True})
        self.assertEqual(result.status_code, 200)
        payload = result.json()
        self.assertTrue(payload.get("ok"))
        self.assertFalse(any(self.originals.glob("*__*.pdf")))
        self.assertFalse(any(self.orders.glob("*__*.xls*")))
        self.assertTrue((self.alias / "aliases.json").is_file())
        self.assertTrue((self.memory / "memory.json").is_file())
        self.assertTrue((self.memory / "option-rules.json").is_file())
        self.assertEqual(
            (self.memory / "option-rules.json").read_text(encoding="utf-8"),
            '{"rules":[{"id":"r1"}]}',
        )


if __name__ == "__main__":
    unittest.main()
