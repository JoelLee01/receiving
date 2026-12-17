"""Business-rule cases for 미송 vs 정상 입고 vs CSV exclusion."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import receiving_rules as rules


def _line(
    *,
    match_id: str,
    marker_text: str,
    qty: int,
    order_qty: int = 5,
    existing_missing: int = 0,
    supplier: str = "테스트",
    row_type: str = "sale",
    product_name: str = "니트가디건",
    color: str = "블랙",
    size: str = "F",
    excel_row: int = 2,
    barcode: str = "111",
    misong_markers: list[str] | None = None,
) -> dict:
    return {
        "match_id": match_id,
        "status": "matched",
        "ocr_product": {
            "supplier": supplier,
            "supplier_status": "confirmed",
            "product_name": product_name,
            "color": color,
            "size": size,
            "quantity": qty,
            "row_type": row_type,
            "combined_text": marker_text,
            "raw_texts": [marker_text],
            "misong_markers": list(misong_markers or []),
            "confirmed": True,
            "review_required": False,
            "auto_accepted": True,
        },
        "order_row": {
            "excel_row": excel_row,
            "barcode": barcode,
            "supplier": supplier,
            "product_name": product_name,
            "option": f"{color}/{size}",
            "order_qty": order_qty,
            "missing_qty": existing_missing,
        },
    }


def _run(matches: list[dict]) -> dict:
    payload = {
        "matches": matches,
        "unmatched_ocr_products": [],
        "pending_ocr_products": [],
        "order_rows_not_in_janggi": [],
    }
    with patch.object(rules, "load_match_run", return_value=payload):
        with patch.object(rules, "load_alias_store", return_value={"entries": []}):
            return rules.apply_receiving_rules("run-biz")


class MisongBusinessRuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.recv = Path(self._tmpdir.name)
        self._patch = patch.object(rules, "ReceivingPath", self.recv)
        self._patch.start()
        self.recv.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmpdir.cleanup()

    def test_1_normal_receive_5(self) -> None:
        line = _run(
            [_line(match_id="n1", marker_text="니트가디건/블랙/F 5", qty=5, order_qty=5)]
        )["lines"][0]
        self.assertEqual(line["received_qty"], 5)
        self.assertEqual(line["missing_qty"], 0)
        self.assertEqual(line["janggi_misong_qty"], 0)
        self.assertTrue(line["include_in_receiving_csv"])
        self.assertEqual(line["process_status"], "received")

    def test_2_normal_3_plus_asterisk_misong_line(self) -> None:
        # Separate janggi lines: normal receive 3 and ※ misong 2 (different order rows).
        result = _run(
            [
                _line(
                    match_id="a",
                    marker_text="상품A/블랙/F 3",
                    qty=3,
                    order_qty=5,
                    product_name="상품A",
                    excel_row=2,
                    barcode="111",
                ),
                _line(
                    match_id="b",
                    marker_text="※상품B/아이보리/F 2",
                    qty=2,
                    order_qty=2,
                    product_name="상품B",
                    color="아이보리",
                    excel_row=3,
                    barcode="222",
                    misong_markers=["※"],
                ),
            ]
        )
        by_id = {item["match_id"]: item for item in result["lines"]}
        self.assertEqual(by_id["a"]["received_qty"], 3)
        self.assertEqual(by_id["a"]["missing_qty"], 2)  # 5+0-3
        self.assertTrue(by_id["a"]["include_in_receiving_csv"])
        self.assertEqual(by_id["b"]["received_qty"], 0)
        self.assertEqual(by_id["b"]["janggi_misong_qty"], 2)
        self.assertEqual(by_id["b"]["missing_qty"], 2)  # 2+0-0
        self.assertFalse(by_id["b"]["include_in_receiving_csv"])

    def test_3_m_plus_misong_5(self) -> None:
        line = _run(
            [_line(match_id="m", marker_text="M+ 니트가디건/블랙/F 5", qty=5, order_qty=5)]
        )["lines"][0]
        self.assertEqual(line["received_qty"], 0)
        self.assertEqual(line["janggi_misong_qty"], 5)
        self.assertEqual(line["missing_qty"], 5)
        self.assertFalse(line["include_in_receiving_csv"])
        self.assertEqual(line["process_status"], "misong_m_plus")

    def test_4_m_minus_prior_misong_received(self) -> None:
        # 발주5 + 기존미송5, M- 로 5 입고 → 최종 미송 5 (별도 컬럼 합산, 이중 해석 아님)
        line = _run(
            [
                _line(
                    match_id="mm",
                    marker_text="M- 니트가디건/블랙/F 5",
                    qty=5,
                    order_qty=5,
                    existing_missing=5,
                )
            ]
        )["lines"][0]
        self.assertEqual(line["received_qty"], 5)
        self.assertEqual(line["missing_qty"], 5)  # 5+5-5
        self.assertEqual(line["janggi_misong_qty"], 0)
        self.assertTrue(line["include_in_receiving_csv"])
        self.assertEqual(line["process_status"], "misong_m_minus_received")
        self.assertNotIn("misong_m_plus", line["process_status"])

    def test_5_prior_misong_with_partial_normal_receive(self) -> None:
        line = _run(
            [
                _line(
                    match_id="p",
                    marker_text="니트가디건/블랙/F 2",
                    qty=2,
                    order_qty=5,
                    existing_missing=3,
                )
            ]
        )["lines"][0]
        self.assertEqual(line["received_qty"], 2)
        self.assertEqual(line["missing_qty"], 6)  # 5+3-2
        self.assertTrue(line["include_in_receiving_csv"])

    def test_6_kamjangkong_circled_sale_receives(self) -> None:
        match = _line(
            match_id="k1",
            marker_text="원피스/블랙/F 2",
            qty=2,
            order_qty=4,
            supplier="깜장콩",
            row_type="sale",
            product_name="원피스",
        )
        match["ocr_product"]["circled_receive"] = True
        line = _run([match])["lines"][0]
        self.assertEqual(line["received_qty"], 2)
        self.assertEqual(line["missing_qty"], 2)
        self.assertTrue(line["include_in_receiving_csv"])
        self.assertEqual(line["process_status"], "kamjangkong_circled_receive")

    def test_7_kamjangkong_unclear_circle_goes_to_review(self) -> None:
        line = _run(
            [
                _line(
                    match_id="k2",
                    marker_text="원피스/블랙/F 3",
                    qty=3,
                    order_qty=3,
                    supplier="깜장콩",
                    row_type="sale",
                    product_name="원피스",
                )
            ]
        )["lines"][0]
        self.assertTrue(line["review_required"])
        self.assertFalse(line["include_in_receiving_csv"])
        self.assertIn("kamjangkong_requires_circled_receive_flag", line["reasons"])

    def test_7b_kamjangkong_uncircled_not_received(self) -> None:
        match = _line(
            match_id="k3",
            marker_text="75롱티/검정 1",
            qty=1,
            order_qty=1,
            supplier="깜장콩",
            row_type="sale",
            product_name="75롱티",
            color="검정",
        )
        match["ocr_product"]["circled_receive"] = False
        line = _run([match])["lines"][0]
        self.assertEqual(line["received_qty"], 0)
        self.assertEqual(line["janggi_misong_qty"], 1)
        self.assertFalse(line["include_in_receiving_csv"])
        self.assertEqual(line["process_status"], "kamjangkong_uncircled_not_received")

    def test_8_marker_glued_to_color_size_still_misong(self) -> None:
        line = _run(
            [
                _line(
                    match_id="g",
                    marker_text="※기모코모반팔T/아이보리 1",
                    qty=1,
                    order_qty=1,
                    product_name="기모코모반팔T",
                    color="아이보리",
                    size="",
                    misong_markers=["※"],
                )
            ]
        )["lines"][0]
        self.assertEqual(line["received_qty"], 0)
        self.assertEqual(line["janggi_misong_qty"], 1)
        self.assertEqual(line["missing_qty"], 1)
        self.assertFalse(line["include_in_receiving_csv"])
        self.assertEqual(line["process_status"], "misong_marker")

    def test_asterisk_full_order_misong(self) -> None:
        line = _run(
            [_line(match_id="full", marker_text="※상품/블랙/F 5", qty=5, order_qty=5)]
        )["lines"][0]
        self.assertEqual(line["received_qty"], 0)
        self.assertEqual(line["missing_qty"], 5)
        self.assertFalse(line["include_in_receiving_csv"])

    def test_final_missing_helper_no_negative(self) -> None:
        self.assertEqual(rules._final_missing_qty(5, 0, 5), 0)
        self.assertEqual(rules._final_missing_qty(5, 0, 8), 0)
        self.assertEqual(rules._final_missing_qty(5, 2, 3), 4)


if __name__ == "__main__":
    unittest.main()
