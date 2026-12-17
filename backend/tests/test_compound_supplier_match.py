"""Compound janggi supplier labels + BS-prefix ↔ digit order codes."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.order_match import match_order_to_ocr
from app.order_worksheet import _supplier_has_pdf
from app.product_code import codes_share_match
from app.supplier_alias import (
    normalize_supplier_name,
    split_supplier_parts,
    strip_supplier_scan_suffix,
    suppliers_match_scope,
)


class CompoundSupplierHelperTests(unittest.TestCase):
    def test_split_comma_and_pdf_suffix(self) -> None:
        self.assertEqual(split_supplier_parts("버튼,깜장콩.pdf"), ["버튼", "깜장콩"])
        self.assertEqual(split_supplier_parts("버튼/깜장콩"), ["버튼", "깜장콩"])
        self.assertEqual(split_supplier_parts("버튼"), ["버튼"])

    def test_scope_matches_parts(self) -> None:
        store = {"entries": []}
        self.assertTrue(suppliers_match_scope("버튼,깜장콩", "버튼", store))
        self.assertTrue(suppliers_match_scope("버튼,깜장콩", "깜장콩", store))
        self.assertFalse(suppliers_match_scope("버튼,깜장콩", "아미", store))

    def test_multipage_scan_suffix_same_supplier(self) -> None:
        self.assertEqual(strip_supplier_scan_suffix("깜장콩1"), "깜장콩")
        self.assertEqual(strip_supplier_scan_suffix("깜장콩2"), "깜장콩")
        self.assertEqual(strip_supplier_scan_suffix("깜장콩_2"), "깜장콩")
        self.assertEqual(normalize_supplier_name("깜장콩1"), normalize_supplier_name("깜장콩"))
        docs = [
            {"filename": "깜장콩1.pdf", "id": "a"},
            {"filename": "깜장콩2.pdf", "id": "b"},
        ]
        self.assertTrue(_supplier_has_pdf("깜장콩", docs))
        self.assertFalse(_supplier_has_pdf("아미", docs))

    def test_codes_share_digit_core(self) -> None:
        self.assertTrue(codes_share_match({"BS2276"}, {"2276"}))
        self.assertTrue(codes_share_match({"BS2368"}, {"BS2368"}))
        self.assertFalse(codes_share_match({"BS2276"}, {"9999"}))


class CompoundSupplierMatchIntegrationTests(unittest.TestCase):
    def test_compound_supplier_bs_code_matches_digit_order_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            match_dir = root / "matches"
            match_dir.mkdir()
            code_links = root / "product-code-links.json"
            code_links.write_text(
                json.dumps({"version": 1, "links": []}), encoding="utf-8"
            )
            name_links = root / "product-name-links.json"
            name_links.write_text(
                json.dumps({"version": 1, "links": []}), encoding="utf-8"
            )

            order_rows = [
                {
                    "excel_row": 2,
                    "barcode": "B-2276",
                    "supplier": "버튼",
                    "product_name": "2276",
                    "option": "블랙",
                    "order_qty": 1,
                    "missing_qty": 0,
                },
                {
                    "excel_row": 3,
                    "barcode": "B-2368",
                    "supplier": "버튼",
                    "product_name": "BS2368",
                    "option": "블랙",
                    "order_qty": 3,
                    "missing_qty": 0,
                },
                {
                    "excel_row": 4,
                    "barcode": "B-OTHER",
                    "supplier": "깜장콩",
                    "product_name": "리뷰ops",
                    "option": "베이지",
                    "order_qty": 1,
                    "missing_qty": 0,
                },
            ]
            ocr_products = [
                {
                    "document_id": "doc-combo",
                    "filename": "버튼,깜장콩.pdf",
                    "row_id": "r1",
                    "supplier": "버튼,깜장콩",
                    "supplier_status": "confirmed",
                    "product_name": "BS-2276",
                    "color": "블랙",
                    "size": "F",
                    "quantity": 1,
                    "row_type": "sale",
                    "confirmed": True,
                    "auto_confirmable": True,
                    "decision": "auto_confirmable",
                    "review_required": False,
                    "raw_texts": ["BS-2276"],
                    "combined_text": "BS-2276 / 블랙 F × 1",
                },
                {
                    "document_id": "doc-combo",
                    "filename": "버튼,깜장콩.pdf",
                    "row_id": "r2",
                    "supplier": "버튼,깜장콩",
                    "supplier_status": "confirmed",
                    "product_name": "BS-2368",
                    "color": "블랙",
                    "size": "F",
                    "quantity": 3,
                    "row_type": "sale",
                    "confirmed": True,
                    "auto_confirmable": True,
                    "decision": "auto_confirmable",
                    "review_required": False,
                    "raw_texts": ["BS-2368"],
                    "combined_text": "BS-2368 / 블랙 F × 3",
                },
            ]

            with patch("app.order_match.MatchPath", match_dir), patch(
                "app.order_match.get_order_workbook",
                return_value={"order_id": "o-btn", "rows": order_rows},
            ), patch(
                "app.order_match.collect_confirmed_ocr_products",
                return_value=ocr_products,
            ), patch(
                "app.product_code.CodeLinksPath", code_links
            ), patch(
                "app.product_name_links.NameLinksPath", name_links
            ), patch(
                "app.order_match.load_alias_store", return_value={"entries": []}
            ), patch(
                "app.order_match.apply_remembered_option_to_ocr",
                side_effect=lambda **kwargs: (
                    kwargs.get("color"),
                    kwargs.get("size"),
                    [],
                ),
            ):
                result = match_order_to_ocr(
                    order_id="o-btn",
                    document_ids=["doc-combo"],
                    filename_by_id={"doc-combo": "버튼,깜장콩.pdf"},
                )

            matched = [m for m in result["matches"] if m["status"] == "matched"]
            unmatched = [m for m in result["matches"] if m["status"] == "unmatched"]
            self.assertEqual(len(matched), 2, result["matches"])
            self.assertEqual(len(unmatched), 0, unmatched)
            products = {
                (m["order_row"]["product_name"], m["order_row"]["supplier"])
                for m in matched
            }
            self.assertIn(("2276", "버튼"), products)
            self.assertIn(("BS2368", "버튼"), products)
            # Learning must use order supplier, not compound OCR label.
            for m in matched:
                self.assertEqual(m["order_row"]["supplier"], "버튼")


if __name__ == "__main__":
    unittest.main()
