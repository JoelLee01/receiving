from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import learning_store as learning_module
from app import main as main_module
from app import option_match_memory as option_module
from app import product_field_memory as memory_module
from app import session_state as session_module
from app import supplier_alias as alias_module
from app import test_data_reset as reset_module
from app.option_match_memory import apply_remembered_option_to_ocr, upsert_option_rule


class LearningSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        root = Path(self._tmpdir.name)
        self.backend = root / "backend"
        storage = self.backend / "storage"
        self.learning = storage / "learning"
        self.alias = self.learning / "supplier-aliases"
        self.memory = self.learning / "product-field-memory"
        self.originals = storage / "originals"
        self.zips = storage / "uploads" / "zips"
        self.orders = storage / "orders" / "originals"
        self.rendered = storage / "temporary" / "rendered"
        self.preprocessed = storage / "results" / "preprocessed"
        self.session = storage / "session"
        for path in (
            self.alias,
            self.memory,
            self.originals,
            self.zips,
            self.orders,
            self.rendered,
            self.preprocessed,
            self.session,
            storage / "orders" / "index",
            storage / "results" / "auto-pipelines",
            storage / "results" / "exports",
        ):
            path.mkdir(parents=True, exist_ok=True)

        (self.alias / "aliases.json").write_text('{"entries":[{"id":"a1"}]}', encoding="utf-8")
        (self.memory / "memory.json").write_text('{"entries":[{"id":"m1"}]}', encoding="utf-8")
        (self.originals / "doc1__a.pdf").write_bytes(b"%PDF")
        (self.orders / "ord1__o.xlsx").write_bytes(b"xlsx")

        self._patches = [
            patch.object(main_module, "BackendPath", self.backend),
            patch.object(main_module, "StoragePath", storage),
            patch.object(main_module, "OriginalsPath", self.originals),
            patch.object(main_module, "ZipUploadsPath", self.zips),
            patch.object(main_module, "RenderedPath", self.rendered),
            patch.object(main_module, "ResultsPath", self.preprocessed),
            patch.object(reset_module, "BackendPath", self.backend),
            patch.object(reset_module, "StoragePath", storage),
            patch.object(learning_module, "BackendPath", self.backend),
            patch.object(learning_module, "StoragePath", storage),
            patch.object(learning_module, "LearningPath", self.learning),
            patch.object(learning_module, "LearningAliasPath", self.alias),
            patch.object(learning_module, "LearningMemoryPath", self.memory),
            patch.object(alias_module, "AliasPath", self.alias),
            patch.object(alias_module, "AliasIndexPath", self.alias / "aliases.json"),
            patch.object(memory_module, "MemoryPath", self.memory),
            patch.object(memory_module, "MemoryIndexPath", self.memory / "memory.json"),
            patch.object(option_module, "MemoryPath", self.memory),
            patch.object(option_module, "RulesPath", self.memory / "option-rules.json"),
            patch.object(session_module, "BackendPath", self.backend),
            patch.object(session_module, "SessionPath", self.session),
            patch.object(session_module, "SessionStateFile", self.session / "work-session.json"),
        ]
        for item in self._patches:
            item.start()
        self.client = TestClient(main_module.app)

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()
        self._tmpdir.cleanup()

    def test_session_end_keeps_learning_and_work_files(self) -> None:
        saved = upsert_option_rule(
            supplier="A",
            product_name="니트가디건",
            kind="color",
            janggi_value="파스템퍼플",
            order_value="퍼플",
        )
        self.assertIn(saved["status"], {"saved", "reused"})

        ended = self.client.post("/api/system/session/end", json={"confirm": True})
        self.assertEqual(ended.status_code, 200)
        body = ended.json()
        self.assertTrue(body.get("ok"))
        self.assertFalse(body.get("destructive"))
        self.assertFalse(body.get("deleted"))
        # Non-destructive: work files must remain.
        self.assertTrue(any(self.originals.glob("*__*.pdf")))
        self.assertTrue(any(self.orders.glob("*__*.xls*")))
        self.assertTrue((self.alias / "aliases.json").is_file())
        self.assertTrue((self.memory / "memory.json").is_file())
        rules = json.loads((self.memory / "option-rules.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(rules.get("rules") or []), 1)

        color, _, notes = apply_remembered_option_to_ocr(
            supplier="A",
            product_name="니트가디건",
            color="파스템퍼플",
            size=None,
        )
        self.assertEqual(color, "퍼플")
        self.assertIn("applied_remembered_color_rule", notes)

        status = self.client.get("/api/system/session")
        self.assertEqual(status.status_code, 200)
        payload = status.json()
        self.assertEqual(payload["mode"], "test")
        self.assertFalse(payload.get("session_end_deletes_data"))
        self.assertTrue(payload.get("work_files_present"))
        self.assertFalse(payload["active"])
        self.assertGreaterEqual(payload["learning"]["option_rules"], 1)


if __name__ == "__main__":
    unittest.main()
