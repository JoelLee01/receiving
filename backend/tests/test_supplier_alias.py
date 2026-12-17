from __future__ import annotations

import io
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from app.order_excel import save_order_workbook
from app.order_match import match_order_to_ocr
from app.supplier_alias import (
    AliasIndexPath,
    normalize_supplier_name,
    suppliers_equivalent,
    suppliers_name_similar,
    unique_similar_order_supplier,
    upsert_alias,
)


def _order_bytes() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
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
    sheet.append(["B1", "블랙바나나", "기모뉴끔OPS", "핑크/F", 2, 0, None, None, ""])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class SupplierAliasTests(unittest.TestCase):
    def setUp(self) -> None:
        if AliasIndexPath.is_file():
            self._backup = AliasIndexPath.read_text(encoding="utf-8")
            AliasIndexPath.unlink()
        else:
            self._backup = None

    def tearDown(self) -> None:
        if self._backup is None:
            AliasIndexPath.unlink(missing_ok=True)
        else:
            AliasIndexPath.write_text(self._backup, encoding="utf-8")

    def test_normalize_case_and_spaces(self) -> None:
        self.assertEqual(normalize_supplier_name("Black  Banana"), "blackbanana")
        self.assertEqual(normalize_supplier_name(" BLACK BANANA "), "blackbanana")

    def test_janggi_soft_suffix_similarity(self) -> None:
        # 장끼 키키.pdf ↔ 발주 키키샵 (별칭 없이도)
        self.assertTrue(suppliers_name_similar("키키", "키키샵"))
        self.assertTrue(suppliers_equivalent("키키", "키키샵"))
        self.assertEqual(
            unique_similar_order_supplier("키키", ["키키샵", "깜장콩", "아미"]),
            "키키샵",
        )
        # Too-short accidental prefix must not win.
        self.assertFalse(suppliers_name_similar("에스", "에스앤에스샵"))
        self.assertFalse(suppliers_name_similar("아미", "아르니"))

    def test_alias_links_ocr_to_order_supplier(self) -> None:
        result = upsert_alias(order_supplier="블랙바나나", alias="Black Banana", confirm=True)
        self.assertEqual(result["status"], "confirmed")
        self.assertTrue(suppliers_equivalent("Black Banana", "블랙바나나"))
        self.assertTrue(suppliers_equivalent("black  banana", "블랙바나나"))
        self.assertFalse(suppliers_equivalent("블랙코튼", "블랙바나나"))

    def test_conflict_does_not_auto_merge(self) -> None:
        upsert_alias(order_supplier="블랙바나나", alias="Black Banana", confirm=True)
        conflict = upsert_alias(order_supplier="다른거래처", alias="Black Banana", confirm=True)
        self.assertEqual(conflict["status"], "review_required")
        self.assertFalse(suppliers_equivalent("다른거래처", "블랙바나나"))

    def test_match_uses_alias(self) -> None:
        upsert_alias(order_supplier="블랙바나나", alias="Black Banana", confirm=True)
        order = save_order_workbook("alias-order.xlsx", _order_bytes())
        ocr_products = [
            {
                "document_id": "doc-a",
                "filename": "블랙바나나.pdf",
                "row_id": "r1",
                "supplier": "Black Banana",
                "supplier_status": "confirmed",
                "product_name": "기모뉴끔OPS",
                "color": "핑크",
                "size": "F",
                "quantity": 1,
                "row_type": "sale",
                "confirmed": True,
                "raw_texts": [],
                "combined_text": "기모뉴끔OPS",
            }
        ]
        with patch("app.order_match.collect_confirmed_ocr_products", return_value=ocr_products):
            matched = match_order_to_ocr(
                order_id=order["order_id"],
                document_ids=["doc-a"],
                filename_by_id={"doc-a": "블랙바나나.pdf"},
            )
        self.assertEqual(matched["summary"]["matched"], 1)
        self.assertEqual(matched["matches"][0]["status"], "matched")
        self.assertTrue(AliasIndexPath.is_file())


if __name__ == "__main__":
    unittest.main()
