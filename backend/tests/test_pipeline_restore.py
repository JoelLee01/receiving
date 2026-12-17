from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main as main_module
from app import processing_history as history_module
from app.receiving_export import ExportsPath


class PipelineRestoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.pipeline_dir = Path(self._tmpdir.name) / "auto-pipelines"
        self.pipeline_dir.mkdir(parents=True, exist_ok=True)
        self._patches = [
            patch.object(history_module, "PipelinePath", self.pipeline_dir),
            patch.object(main_module, "list_processing_history", history_module.list_processing_history),
            patch.object(main_module, "get_latest_pipeline", history_module.get_latest_pipeline),
            patch.object(main_module, "load_pipeline", history_module.load_pipeline),
        ]
        for item in self._patches:
            item.start()
        self.client = TestClient(main_module.app)

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()
        self._tmpdir.cleanup()

    def _write_pipeline(self, *, created_at: str, export_id: str | None = None) -> str:
        pipeline_id = str(uuid.uuid4())
        if export_id:
            export_dir = ExportsPath / export_id
            export_dir.mkdir(parents=True, exist_ok=True)
            for name in (
                "입고엑셀.csv",
                "완료엑셀.xlsx",
                "교환차감리스트.csv",
                "미송확인필요거래처.csv",
                "처리결과요약.json",
            ):
                (export_dir / name).write_text("ok", encoding="utf-8")
        payload = {
            "pipeline_id": pipeline_id,
            "created_at": created_at,
            "order_id": "order-restore",
            "match_run_id": "match-1",
            "receiving_run_id": "recv-1",
            "export_id": export_id,
            "summary": {
                "janggi_product_rows": 12,
                "janggi_qty_extracted": 10,
                "janggi_linked_to_order": 4,
                "receivable_lines": 3,
                "exception_review_lines": 2,
                "order_rows": 20,
            },
            "exceptions": [{"kind": "ocr", "review_required": True}],
            "csv_skipped": [],
            "receiving": {"lines": []},
            "match": {"document_ids": ["doc-1"]},
        }
        (self.pipeline_dir / f"{pipeline_id}.json").write_text(
            json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )
        return pipeline_id

    def test_latest_endpoint_returns_newest_pipeline(self) -> None:
        older = self._write_pipeline(created_at="2026-12-15T00:00:00Z")
        newer_export = str(uuid.uuid4())
        newer = self._write_pipeline(created_at="2026-12-16T12:00:00Z", export_id=newer_export)

        with patch.object(history_module, "get_order_workbook", return_value={"filename": "발주.xlsx"}):
            empty = self.client.get("/api/receiving/pipelines/latest")
            self.assertEqual(empty.status_code, 200)
            body = empty.json()
            self.assertIsNotNone(body["pipeline"])
            self.assertEqual(body["pipeline"]["pipeline_id"], newer)
            self.assertEqual(body["pipeline"]["export_id"], newer_export)
            self.assertEqual(body["pipeline"]["summary"]["receivable_lines"], 3)
            self.assertEqual(body["pipeline"]["order_filename"], "발주.xlsx")
            self.assertNotEqual(body["pipeline"]["pipeline_id"], older)

            detail = self.client.get(f"/api/receiving/pipelines/{newer}")
            self.assertEqual(detail.status_code, 200)
            self.assertEqual(detail.json()["pipeline_id"], newer)

    def test_latest_endpoint_empty_history(self) -> None:
        response = self.client.get("/api/receiving/pipelines/latest")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["pipeline"])


if __name__ == "__main__":
    unittest.main()
