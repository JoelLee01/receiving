from __future__ import annotations

import json
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from app.processing_history import PipelinePath, list_processing_history
from app.receiving_export import ExportsPath


class ProcessingHistoryTests(unittest.TestCase):
    def test_lists_pipeline_summaries_without_mutating_storage(self) -> None:
        pipeline_id = str(uuid.uuid4())
        export_id = str(uuid.uuid4())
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
            "created_at": "2026-12-16T01:00:00Z",
            "order_id": "order-x",
            "export_id": export_id,
            "summary": {
                "janggi_product_rows": 12,
                "janggi_linked_to_order": 4,
                "receivable_lines": 3,
                "exception_review_lines": 2,
                "received_qty_total": 5,
                "exchange_count": 1,
            },
            "match": {"document_ids": ["doc-1", "doc-2"]},
            "exceptions": [{"supplier": "루리", "kind": "ocr"}],
            "csv_skipped": [],
        }
        path = PipelinePath / f"{pipeline_id}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        with patch("app.processing_history.get_order_workbook", return_value={"filename": "발주.xlsx"}):
            result = list_processing_history(limit=20)

        hit = next(item for item in result["items"] if item["pipeline_id"] == pipeline_id)
        self.assertEqual(hit["order_filename"], "발주.xlsx")
        self.assertEqual(hit["document_count"], 2)
        self.assertTrue(hit["download_ready"])
        self.assertEqual(hit["janggi_product_rows"], 12)
        self.assertIn("루리", hit["suppliers"])
        self.assertTrue(path.is_file())


if __name__ == "__main__":
    unittest.main()
