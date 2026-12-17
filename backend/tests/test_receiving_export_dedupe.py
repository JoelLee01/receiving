"""입고엑셀 must not multiply desk received_qty across multi-OCR lines."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from app import receiving_export as export_mod
from app.receiving_export import build_export_bundle
from app.receiving_rules import ReceivingPath


class ReceivingExportDedupeTests(unittest.TestCase):
    def setUp(self) -> None:
        # Keep under BackendPath so relative_to(BackendPath) in export meta works.
        self.exports = export_mod.BackendPath / "storage" / "results" / "_test_exports"
        if self.exports.exists():
            for child in self.exports.iterdir():
                if child.is_dir():
                    for f in child.glob("*"):
                        f.unlink()
                    child.rmdir()
        self.exports.mkdir(parents=True, exist_ok=True)
        self._patches = [
            patch.object(export_mod, "ExportsPath", self.exports),
            patch.object(export_mod, "load_match_run", self._load_match),
            patch.object(export_mod, "load_receiving_run", self._load_receiving),
            patch.object(export_mod, "load_worksheet_store", self._load_desk),
            patch.object(export_mod, "write_complete_workbook_from_order", self._fake_complete),
        ]
        for p in self._patches:
            p.start()
        self.match_run_id = str(uuid.uuid4())
        self.receiving_run_id = str(uuid.uuid4())
        self.order_id = "order-butter"
        self.desk_edits = {"4": {"received_qty": 2}}

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        if self.exports.exists():
            for child in list(self.exports.iterdir()):
                if child.is_file():
                    child.unlink()
                elif child.is_dir():
                    for f in child.glob("*"):
                        f.unlink()
                    child.rmdir()
            self.exports.rmdir()

    def _load_match(self, _match_run_id: str) -> dict:
        return {
            "match_run_id": self.match_run_id,
            "order_id": self.order_id,
        }

    def _load_receiving(self, _receiving_run_id: str) -> dict:
        # Three OCR links to the same excel_row (깜장콩 버터/핑크).
        lines = []
        for i in range(3):
            lines.append(
                {
                    "match_id": f"m{i}",
                    "excel_row": 4,
                    "barcode": "B-0024869613624",
                    "supplier": "깜장콩",
                    "product_name": "버터",
                    "option": "핑크",
                    "order_qty": 0,
                    "received_qty": None,
                    "include_in_receiving_csv": False,
                    "review_required": True,
                    "process_status": "review_required",
                    "reasons": ["kamjangkong_requires_circled_receive_flag"],
                }
            )
        return {
            "receiving_run_id": self.receiving_run_id,
            "match_run_id": self.match_run_id,
            "lines": lines,
            "summary": {},
            "exchange_rows": [],
            "review_suppliers": [],
        }

    def _load_desk(self, _order_id: str) -> dict:
        return {"edits": self.desk_edits, "cancelled": {}, "excluded_ocr": []}

    def _fake_complete(self, **_kwargs) -> dict:
        return {"mode": "test"}

    def test_desk_qty_counted_once_per_excel_row(self) -> None:
        bundle = build_export_bundle(self.receiving_run_id)
        export_dir = Path(bundle["paths"]["dir"])
        csv_path = export_dir / "입고엑셀.csv"
        with csv_path.open(encoding="cp949") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["바코드번호"], "B-0024869613624")
        # Must be 2, not 2×3=6.
        self.assertEqual(int(rows[0]["입고수량"]), 2)


if __name__ == "__main__":
    unittest.main()
