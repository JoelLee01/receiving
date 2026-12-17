"""Supplier-scoped product name learning + safe soft option auto-match."""

from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from app.order_match import _option_soft_compatible, match_order_to_ocr
from app.product_name_links import (
    lookup_product_name_link,
    upsert_product_name_link,
)


class ProductNameLinkTests(unittest.TestCase):
    def test_upsert_and_lookup_supplier_scoped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "product-name-links.json"
            with patch("app.product_name_links.NameLinksPath", path):
                saved = upsert_product_name_link(
                    supplier="이레",
                    ocr_product_name="루즈핏라운드넥원피스(LE-2326)",
                    order_product_name="LE2326",
                )
                self.assertEqual(saved["status"], "saved")
                hit = lookup_product_name_link(
                    supplier="이레",
                    ocr_product_name="루즈핏라운드넥원피스(LE-2326)",
                )
                self.assertIsNotNone(hit)
                self.assertEqual(hit["order_product_name"], "LE2326")
                # Other supplier must not see it.
                self.assertIsNone(
                    lookup_product_name_link(
                        supplier="버튼",
                        ocr_product_name="루즈핏라운드넥원피스(LE-2326)",
                    )
                )
                conflict = upsert_product_name_link(
                    supplier="이레",
                    ocr_product_name="루즈핏라운드넥원피스(LE-2326)",
                    order_product_name="OTHER",
                )
                self.assertEqual(conflict["status"], "conflict")

    def test_soft_allows_ocr_size_when_order_color_only(self) -> None:
        self.assertTrue(
            _option_soft_compatible(
                ocr_color="라이트베이지",
                ocr_size="L",
                order_color="라이트베이지",
                order_size=None,
                same_name_color_order_count=1,
            )
        )
        self.assertFalse(
            _option_soft_compatible(
                ocr_color="라이트베이지",
                ocr_size="L",
                order_color="딥베이지",
                order_size=None,
                same_name_color_order_count=1,
            )
        )


class ProductNameMatchIntegrationTests(unittest.TestCase):
    def test_learned_name_link_auto_matches_unique_option(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            match_dir = root / "matches"
            match_dir.mkdir()
            name_links = root / "product-name-links.json"
            name_links.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "links": [
                            {
                                "id": str(uuid.uuid4()),
                                "supplier": "재미주",
                                "ocr_product_name": "보카시ops",
                                "order_product_name": "보카브이ops",
                                "use_count": 1,
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            order_rows = [
                {
                    "excel_row": 1,
                    "barcode": "B1",
                    "supplier": "재미주",
                    "product_name": "보카브이ops",
                    "option": "블랙",
                    "order_qty": 1,
                }
            ]
            ocr = [
                {
                    "document_id": "d1",
                    "row_id": "r1",
                    "supplier": "재미주",
                    "supplier_status": "confirmed",
                    "product_name": "보카시ops",
                    "color": "블랙",
                    "size": "F",
                    "quantity": 1,
                    "row_type": "sale",
                    "auto_confirmable": True,
                    "review_required": False,
                    "combined_text": "보카시ops/블랙/F",
                }
            ]
            with (
                patch("app.order_match.MatchPath", match_dir),
                patch("app.product_name_links.NameLinksPath", name_links),
                patch("app.order_match.get_order_workbook", return_value={"rows": order_rows}),
                patch(
                    "app.order_match.collect_confirmed_ocr_products",
                    return_value=ocr,
                ),
                patch("app.order_match._auto_link_filename_aliases", return_value={"linked": [], "count": 0}),
                patch("app.product_code.upsert_product_code_link", return_value={"status": "skipped"}),
                patch("app.product_name_links.upsert_product_name_link", return_value={"status": "reused"}),
            ):
                result = match_order_to_ocr(order_id="o1", document_ids=["d1"], filename_by_id={"d1": "a.pdf"})
            item = result["matches"][0]
            self.assertEqual(item["status"], "matched")
            self.assertIn("auto_match_learned_product_name", item["reasons"])


if __name__ == "__main__":
    unittest.main()
