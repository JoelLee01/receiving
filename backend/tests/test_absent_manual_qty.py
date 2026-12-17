"""Absent-from-receipt order options can be entered via manual qty."""

from __future__ import annotations

import json
import unittest
import uuid
from unittest.mock import patch

from app import manual_order_qty
from app.order_match import MatchPath
from app.receiving_rules import apply_receiving_rules


def _write_match_run(payload: dict) -> dict:
    match_run_id = payload.get("match_run_id") or str(uuid.uuid4())
    payload["match_run_id"] = match_run_id
    path = MatchPath / f"{match_run_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


class AbsentManualQtyTests(unittest.TestCase):
    def test_order_only_lines_keep_excel_row_and_manual_overrides(self) -> None:
        order_id = f"order-absent-{uuid.uuid4()}"
        match = _write_match_run(
            {
                "order_id": order_id,
                "document_ids": ["doc-ruri"],
                "summary": {},
                "matches": [
                    {
                        "match_id": "m1",
                        "status": "matched",
                        "reasons": ["manual_match"],
                        "order_row": {
                            "excel_row": 16,
                            "barcode": "B-GRAY",
                            "supplier": "루리",
                            "product_name": "기모펜던트후드롱ops",
                            "option": "그레이",
                            "order_qty": 3,
                            "missing_qty": 0,
                        },
                        "ocr_product": {
                            "document_id": "doc-ruri",
                            "row_id": "r1",
                            "supplier": "루리",
                            "supplier_status": "confirmed",
                            "product_name": "기모펜던트후드롱ops",
                            "color": "그레이",
                            "quantity": 3,
                            "row_type": "sale",
                            "confirmed": True,
                            "raw_texts": ["기모펜던트"],
                            "combined_text": "기모펜던트 그레이 3",
                        },
                    }
                ],
                "order_rows_not_in_janggi": [
                    {
                        "excel_row": 18,
                        "barcode": "B-BLACK",
                        "supplier": "루리",
                        "product_name": "기모펜던트후드롱ops",
                        "option": "블랙",
                        "order_qty": 2,
                        "missing_qty": 0,
                    }
                ],
                "unmatched_ocr_products": [],
                "pending_ocr_products": [],
            }
        )

        with patch.object(manual_order_qty, "ManualPath") as manual_path_mock:
            from pathlib import Path
            import tempfile

            with tempfile.TemporaryDirectory() as tmp:
                manual_dir = Path(tmp)
                manual_path_mock.__truediv__ = lambda self, other: manual_dir / other
                # Point ManualPath at temp dir for load/save.
                with patch.object(manual_order_qty, "ManualPath", manual_dir):
                    first = apply_receiving_rules(match["match_run_id"])
                    cleared = [line for line in first["lines"] if line.get("barcode") == "B-BLACK"]
                    self.assertEqual(len(cleared), 1)
                    self.assertEqual(cleared[0].get("excel_row"), 18)
                    self.assertEqual(cleared[0].get("process_status"), "order_qty_cleared")
                    self.assertEqual(cleared[0].get("received_qty"), 0)

                    manual_order_qty.save_manual_entries(
                        order_id=order_id,
                        document_id="doc-ruri",
                        supplier="루리",
                        entries=[
                            {
                                "excel_row": 18,
                                "received_qty": 2,
                                "missing_qty": 0,
                                "barcode": "B-BLACK",
                                "product_name": "기모펜던트후드롱ops",
                                "option": "블랙",
                            }
                        ],
                    )
                    second = apply_receiving_rules(match["match_run_id"])
                    overridden = [
                        line for line in second["lines"] if line.get("barcode") == "B-BLACK"
                    ]
                    self.assertEqual(len(overridden), 1)
                    self.assertEqual(overridden[0].get("received_qty"), 2)
                    self.assertTrue(overridden[0].get("include_in_receiving_csv"))
                    self.assertEqual(overridden[0].get("source"), "manual_order_qty")
                    self.assertIn(
                        "manual_order_qty_absent_from_receipt",
                        overridden[0].get("reasons") or [],
                    )


if __name__ == "__main__":
    unittest.main()
