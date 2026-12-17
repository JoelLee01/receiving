"""Product-first matching: identify product, then score options (color/size/qty)."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from openpyxl import Workbook
import io

from app.order_excel import save_order_workbook
from app.order_match import match_order_to_ocr, _color_score_against_option, _qty_consistency_bonus


def _order_bytes(rows: list[list[object]]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "발주"
    sheet.append(
        [
            "바코드번호",
            "공급처명",
            "사입상품명",
            "옵션내용",
            "발주수량",
            "미송",
            "교환",
            "입고수량",
            "옵션메모3",
        ]
    )
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _ocr(
    *,
    row_id: str,
    product_name: str,
    color: str,
    size: str = "F",
    quantity: int = 2,
    supplier: str = "테스트샵",
) -> dict:
    return {
        "document_id": "doc-pf",
        "filename": f"{supplier}.pdf",
        "row_id": row_id,
        "supplier": supplier,
        "supplier_status": "confirmed",
        "product_name": product_name,
        "color": color,
        "size": size,
        "quantity": quantity,
        "row_type": "sale",
        "confirmed": True,
        "raw_texts": [f"{product_name} {color} {size} {quantity}"],
        "combined_text": f"{product_name} {color} {size} {quantity}",
    }


class ProductFirstMatchTests(unittest.TestCase):
    def test_dbe_abbr_maps_to_dark_beige_option(self) -> None:
        order = save_order_workbook(
            "pf-dbe.xlsx",
            _order_bytes(
                [
                    ["1", "테스트샵", "기모코모반팔T", "아이보리/FREE", 3, 0, None, None, ""],
                    ["2", "테스트샵", "기모코모반팔T", "다크베이지/FREE", 2, 2, None, None, ""],
                    ["3", "테스트샵", "기모코모반팔T", "그레이/FREE", 5, 0, None, None, ""],
                    ["4", "테스트샵", "기모코모반팔T", "블랙/FREE", 1, 0, None, None, ""],
                ]
            ),
        )
        ocr_products = [
            _ocr(row_id="r1", product_name="기모코모반팔T", color="D/BE", size="F", quantity=2)
        ]
        with patch("app.order_match.collect_confirmed_ocr_products", return_value=ocr_products):
            result = match_order_to_ocr(
                order_id=order["order_id"],
                document_ids=["doc-pf"],
                filename_by_id={"doc-pf": "테스트샵.pdf"},
            )
        match = result["matches"][0]
        self.assertEqual(match["status"], "matched")
        self.assertEqual((match.get("order_row") or {}).get("option"), "다크베이지/FREE")
        # Exact alias path may use high_confidence; soft path adds product_first_option_score.
        self.assertTrue(
            any(
                r in (match.get("reasons") or [])
                for r in ("auto_match_high_confidence", "product_first_option_score", "auto_match_product_first_option")
            )
        )
        detail = match.get("option_score_detail") or {}
        self.assertGreaterEqual(float(detail.get("color_score") or 0), 0.88)

    def test_unknown_color_keeps_product_for_review_not_unmatched(self) -> None:
        order = save_order_workbook(
            "pf-navy.xlsx",
            _order_bytes(
                [
                    ["1", "테스트샵", "매니 니트", "베이지/F", 5, 0, None, None, ""],
                    ["2", "테스트샵", "매니 니트", "블랙/F", 3, 0, None, None, ""],
                ]
            ),
        )
        ocr_products = [
            _ocr(row_id="r2", product_name="매니 니트", color="네이비", size="F", quantity=3)
        ]
        with patch("app.order_match.collect_confirmed_ocr_products", return_value=ocr_products):
            result = match_order_to_ocr(
                order_id=order["order_id"],
                document_ids=["doc-pf"],
                filename_by_id={"doc-pf": "테스트샵.pdf"},
            )
        match = result["matches"][0]
        self.assertEqual(match["status"], "review_required")
        self.assertIn("product_first_held_for_review", match.get("reasons") or [])
        self.assertIsNotNone(match.get("suggested_order_row"))
        self.assertTrue(match.get("candidate_scores"))

    def test_qty_bonus_prefers_misong_aligned_option_when_colors_close(self) -> None:
        # Helper unit: misong qty alignment yields higher bonus than plain order qty.
        bonus_misong, reason_m = _qty_consistency_bonus(2, 5, 2)
        bonus_order, reason_o = _qty_consistency_bonus(2, 2, 0)
        self.assertEqual(reason_m, "qty_matches_existing_misong")
        self.assertEqual(reason_o, "qty_matches_order_qty")
        self.assertGreater(bonus_misong, bonus_order)

    def test_color_score_dbe_vs_dark_beige(self) -> None:
        score, reason = _color_score_against_option("D/BE", "다크베이지")
        self.assertGreaterEqual(score, 0.88)
        self.assertTrue(reason)

    def test_color_score_dbr_vs_deep_brown_option(self) -> None:
        score, reason = _color_score_against_option("D / BR", "딥브라운")
        self.assertGreaterEqual(score, 0.88)
        self.assertTrue(reason)

    def test_bad_color_memory_does_not_block_exact_option(self) -> None:
        """Remembered rewrite 블랙→아이보리 must not beat exact 블랙 option."""
        order = save_order_workbook(
            "pf-black-mem.xlsx",
            _order_bytes(
                [
                    ["1", "테스트샵", "2276", "블랙", 1, 0, None, None, ""],
                    ["2", "테스트샵", "2276", "아이보리", 1, 0, None, None, ""],
                ]
            ),
        )
        ocr_products = [
            _ocr(row_id="r-bk", product_name="BS-2276", color="블랙", size="F", quantity=1)
        ]

        def _fake_memory(**_kwargs):
            return "아이보리", "F", ["applied_remembered_color_rule"]

        with (
            patch("app.order_match.collect_confirmed_ocr_products", return_value=ocr_products),
            patch("app.order_match.apply_remembered_option_to_ocr", side_effect=_fake_memory),
        ):
            result = match_order_to_ocr(
                order_id=order["order_id"],
                document_ids=["doc-pf"],
                filename_by_id={"doc-pf": "테스트샵.pdf"},
            )
        match = result["matches"][0]
        self.assertEqual(match["status"], "matched")
        self.assertEqual((match.get("order_row") or {}).get("option"), "블랙")


if __name__ == "__main__":
    unittest.main()
