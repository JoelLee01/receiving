"""Product-code extract + code-priority matching."""

from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from app.order_match import MatchPath, match_order_to_ocr
from app.product_code import (
    codes_equivalent,
    extract_product_codes,
    filter_codes_present_in_order,
    normalize_product_code,
    primary_product_code,
    upsert_product_code_link,
)


class ProductCodeNormalizeTests(unittest.TestCase):
    def test_normalize_variants(self) -> None:
        for raw in ["LE-2326", "LE2326", "LE 2326", "(LE-2326)", "le-2326"]:
            self.assertEqual(normalize_product_code(raw), "LE2326")

    def test_extract_from_korean_name(self) -> None:
        codes = extract_product_codes("루즈핏라운드넥원피스(LE-2326)")
        self.assertTrue(codes)
        self.assertEqual(codes[0]["normalized"], "LE2326")
        self.assertEqual(codes[0]["confidence"], "high")

    def test_bare_year_not_code(self) -> None:
        codes = extract_product_codes("신상 2026 원피스")
        self.assertFalse(any(c["normalized"] == "2026" for c in codes))

    def test_order_name_whole_code(self) -> None:
        info = primary_product_code("LE2326")
        self.assertIsNotNone(info)
        self.assertEqual(info["normalized"], "LE2326")

    def test_reject_size_price_false_codes(self) -> None:
        codes = extract_product_codes("기모단추후드OPS/회색/F 17,000 1 17,000")
        norms = {c["normalized"] for c in codes}
        self.assertNotIn("F17", norms)
        self.assertFalse(any("000" in n and len(n) >= 10 for n in norms))

    def test_digit_only_product_name(self) -> None:
        info = primary_product_code("1605")
        self.assertIsNotNone(info)
        self.assertEqual(info["normalized"], "1605")
        info2 = primary_product_code("1910-1")
        self.assertIsNotNone(info2)
        self.assertEqual(info2["normalized"], "19101")

    def test_slash_head_digit_code(self) -> None:
        codes = extract_product_codes("※1605/BE/F 28,000")
        norms = {c["normalized"] for c in codes}
        self.assertIn("1605", norms)
        self.assertNotIn("F28", norms)

    def test_letter_prefix_digit_core_order_presence(self) -> None:
        """BS-2325 on OCR ↔ order name 2325 (prefix stripped only if core exists)."""
        self.assertTrue(codes_equivalent("BS-2325", "2325"))
        self.assertTrue(codes_equivalent("DK-047", "047"))
        self.assertFalse(codes_equivalent("BS-2368X", "2368"))
        codes = extract_product_codes("BS-2325")
        present = filter_codes_present_in_order(codes, ["2325", "2692"])
        self.assertTrue(present)
        self.assertEqual(present[0]["normalized"], "2325")
        damaged = extract_product_codes("BS-2368X")
        self.assertFalse(filter_codes_present_in_order(damaged, ["2368", "BS2368"]))


class ProductCodeMatchIntegrationTests(unittest.TestCase):
    def test_code_match_auto_when_unique_option(self) -> None:
        """OCR long name + order short code + unique color → auto match."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            match_dir = root / "matches"
            match_dir.mkdir()
            code_links = root / "product-code-links.json"
            code_links.write_text(
                json.dumps({"version": 1, "links": []}), encoding="utf-8"
            )

            order_rows = [
                {
                    "excel_row": 10,
                    "barcode": "B1",
                    "supplier": "이레",
                    "product_name": "LE2326",
                    "option": "딥베이지",
                    "order_qty": 1,
                    "missing_qty": 0,
                },
                {
                    "excel_row": 11,
                    "barcode": "B2",
                    "supplier": "이레",
                    "product_name": "LE2326",
                    "option": "블랙",
                    "order_qty": 1,
                    "missing_qty": 0,
                },
            ]
            ocr_products = [
                {
                    "document_id": "doc-ire",
                    "filename": "이레.pdf",
                    "row_id": "r1",
                    "supplier": "이레",
                    "supplier_status": "confirmed",
                    "product_name": "루즈핏라운드넥원피스(LE-2326)",
                    "color": "딥베이지",
                    "size": None,
                    "quantity": 1,
                    "row_type": "sale",
                    "confirmed": True,
                    "auto_confirmable": True,
                    "decision": "auto_confirmable",
                    "review_required": False,
                    "raw_texts": ["루즈핏라운드넥원피스(LE-2326)/딥베이지"],
                    "combined_text": "루즈핏라운드넥원피스(LE-2326)/딥베이지 1",
                }
            ]

            with patch("app.order_match.MatchPath", match_dir), patch(
                "app.order_match.get_order_workbook",
                return_value={"order_id": "o1", "rows": order_rows},
            ), patch(
                "app.order_match.collect_confirmed_ocr_products",
                return_value=ocr_products,
            ), patch(
                "app.product_code.CodeLinksPath", code_links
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
                    order_id="o1",
                    document_ids=["doc-ire"],
                    filename_by_id={"doc-ire": "이레.pdf"},
                )
            matched = [m for m in result["matches"] if m["status"] == "matched"]
            self.assertEqual(len(matched), 1)
            self.assertIn("auto_match_product_code", matched[0]["reasons"])
            self.assertEqual(matched[0]["order_row"]["option"], "딥베이지")

    def test_code_match_ambiguous_colors_stay_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            match_dir = root / "matches"
            match_dir.mkdir()
            code_links = root / "product-code-links.json"
            code_links.write_text(
                json.dumps({"version": 1, "links": []}), encoding="utf-8"
            )
            order_rows = [
                {
                    "excel_row": 10,
                    "barcode": "B1",
                    "supplier": "이레",
                    "product_name": "LE2326",
                    "option": "딥베이지",
                    "order_qty": 1,
                    "missing_qty": 0,
                },
                {
                    "excel_row": 11,
                    "barcode": "B2",
                    "supplier": "이레",
                    "product_name": "LE2326",
                    "option": "라이트베이지",
                    "order_qty": 1,
                    "missing_qty": 0,
                },
            ]
            ocr_products = [
                {
                    "document_id": "doc-ire",
                    "filename": "이레.pdf",
                    "row_id": "r1",
                    "supplier": "이레",
                    "supplier_status": "confirmed",
                    "product_name": "루즈핏라운드넥원피스(LE-2326)",
                    "color": "베이지",
                    "size": "L",
                    "quantity": 1,
                    "row_type": "sale",
                    "confirmed": True,
                    "auto_confirmable": True,
                    "decision": "auto_confirmable",
                    "review_required": False,
                    "raw_texts": ["LE-2326/L/BE"],
                    "combined_text": "루즈핏라운드넥원피스(LE-2326)/L/BE",
                }
            ]
            with patch("app.order_match.MatchPath", match_dir), patch(
                "app.order_match.get_order_workbook",
                return_value={"order_id": "o1", "rows": order_rows},
            ), patch(
                "app.order_match.collect_confirmed_ocr_products",
                return_value=ocr_products,
            ), patch(
                "app.product_code.CodeLinksPath", code_links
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
                    order_id="o1",
                    document_ids=["doc-ire"],
                    filename_by_id={"doc-ire": "이레.pdf"},
                )
            item = result["matches"][0]
            self.assertEqual(item["status"], "review_required")
            self.assertTrue(
                any("product_code" in r for r in item["reasons"]),
                item["reasons"],
            )


if __name__ == "__main__":
    unittest.main()
