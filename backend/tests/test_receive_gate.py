"""ReceiveGate: block absurd OCR qty from auto stock-in."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import receiving_rules as rules
from app.receive_gate import receive_qty_ceiling, validate_receive_line


class ReceiveGateUnitTests(unittest.TestCase):
    def test_ceiling_order_plus_misong(self) -> None:
        self.assertEqual(
            receive_qty_ceiling({"order_qty": 1, "missing_qty": 0}),
            1,
        )
        self.assertEqual(
            receive_qty_ceiling({"order_qty": 0, "missing_qty": 1}),
            1,
        )
        self.assertEqual(
            receive_qty_ceiling({"order_qty": 3, "missing_qty": 1}),
            4,
        )

    def test_qty_exceeds_ceiling_blocked(self) -> None:
        gate = validate_receive_line(
            ocr={
                "raw_texts": ["보카시ops/블랙/F", "20,000", "7", "140,000"],
                "combined_text": "보카시ops/블랙/F 20,000 7 140,000",
                "quantity": 7,
            },
            order_row={"order_qty": 1, "missing_qty": 0},
            proposed_qty=7,
        )
        self.assertFalse(gate["ok"])
        self.assertIn("receive_gate_qty_exceeds_order_plus_misong", gate["reasons"])

    def test_jammyjoo_money_conflict_blocks_spurious_7(self) -> None:
        # 총액 20,0p0 → 20,000이면 수량 1이 맞고 OCR 7은 거부.
        gate = validate_receive_line(
            ocr={
                "raw_texts": ["8184", "보카시ops/블랙/F", "20,000", "7", "20,0p0"],
                "combined_text": "8184 보카시ops/블랙/F 20,000 7 20,0p0",
                "quantity": 7,
            },
            order_row={"order_qty": 1, "missing_qty": 0},
            proposed_qty=7,
        )
        self.assertFalse(gate["ok"])
        self.assertTrue(
            any("receive_gate_qty_conflicts_unit_times_total" in r for r in gate["reasons"])
            or any("receive_gate_qty_exceeds_order_plus_misong" in r for r in gate["reasons"])
        )

    def test_matching_qty_passes(self) -> None:
        gate = validate_receive_line(
            ocr={
                "raw_texts": ["보카시ops/브라운/F", "20,000", "1", "20,000"],
                "combined_text": "보카시ops/브라운/F 20,000 1 20,000",
                "quantity": 1,
            },
            order_row={"order_qty": 1, "missing_qty": 0},
            proposed_qty=1,
        )
        self.assertTrue(gate["ok"])
        self.assertIn("receive_gate_passed", gate["reasons"])


def _match_run(
    *,
    marker_text: str,
    qty: int,
    order_qty: int = 5,
    missing_qty: int = 0,
    product_name: str = "니트가디건",
    raw_texts: list[str] | None = None,
) -> dict:
    raw = raw_texts or [marker_text]
    return {
        "matches": [
            {
                "match_id": "m1",
                "status": "matched",
                "ocr_product": {
                    "supplier": "테스트",
                    "supplier_status": "confirmed",
                    "product_name": product_name,
                    "color": "블랙",
                    "size": "F",
                    "quantity": qty,
                    "row_type": "sale",
                    "combined_text": marker_text,
                    "raw_texts": raw,
                    "confirmed": True,
                    "review_required": False,
                    "auto_accepted": True,
                },
                "order_row": {
                    "excel_row": 2,
                    "barcode": "111",
                    "supplier": "테스트",
                    "product_name": product_name,
                    "option": "블랙/F",
                    "order_qty": order_qty,
                    "missing_qty": missing_qty,
                },
            }
        ],
        "unmatched_ocr_products": [],
        "pending_ocr_products": [],
        "order_rows_not_in_janggi": [],
    }


class ReceiveGateReceivingIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.recv = Path(self._tmpdir.name)
        self._patch = patch.object(rules, "ReceivingPath", self.recv)
        self._patch.start()
        self.recv.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmpdir.cleanup()

    def test_over_ceiling_goes_to_review_not_receive(self) -> None:
        run = _match_run(
            marker_text="보카시ops/블랙/F 20,000 7 20,0p0",
            qty=7,
            order_qty=1,
            missing_qty=0,
            product_name="보카브이ops",
            raw_texts=["보카시ops/블랙/F", "20,000", "7", "20,0p0"],
        )
        with patch.object(rules, "load_match_run", return_value=run):
            with patch.object(rules, "load_alias_store", return_value={"entries": []}):
                line = rules.apply_receiving_rules("run-gate")["lines"][0]
        self.assertTrue(line["review_required"])
        self.assertIsNone(line["received_qty"])
        self.assertFalse(line["include_in_receiving_csv"])
        self.assertIn("receive_gate_blocked_auto_receive", line["reasons"])

    def test_asterisk_still_zero_receive_without_gate_block(self) -> None:
        run = _match_run(
            marker_text="※BS-2368/BK/F 3",
            qty=3,
            order_qty=3,
            missing_qty=1,
            product_name="BS2368",
            raw_texts=["※BS-2368/BK/F", "23,000", "3", "69,000"],
        )
        # Inject stale page marker — row ※ must still win (zero receive).
        run["matches"][0]["ocr_product"]["misong_markers"] = ["※", "미송분발송"]
        with patch.object(rules, "load_match_run", return_value=run):
            with patch.object(rules, "load_alias_store", return_value={"entries": []}):
                line = rules.apply_receiving_rules("run-ast")["lines"][0]
        self.assertEqual(line["received_qty"], 0)
        self.assertEqual(line["process_status"], "misong_marker")
        self.assertFalse(line["include_in_receiving_csv"])

    def test_normal_in_ceiling_still_receives(self) -> None:
        run = _match_run(
            marker_text="니트가디건/블랙/F 3",
            qty=3,
            order_qty=5,
            missing_qty=0,
            raw_texts=["니트가디건/블랙/F", "10,000", "3", "30,000"],
        )
        with patch.object(rules, "load_match_run", return_value=run):
            with patch.object(rules, "load_alias_store", return_value={"entries": []}):
                line = rules.apply_receiving_rules("run-ok")["lines"][0]
        self.assertEqual(line["received_qty"], 3)
        self.assertTrue(line["include_in_receiving_csv"])
        self.assertFalse(line["review_required"])


if __name__ == "__main__":
    unittest.main()
