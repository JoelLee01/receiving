from __future__ import annotations

import unittest

from app.ocr_product_validation import validate_product_row
from app.ocr_row_type import classify_row_type
from app.order_match import product_name_score


def _fields(**overrides):
    base = {
        "product_name": {"value": "기모뉴끔OPS", "status": "extracted", "evidence": [], "reasons": []},
        "color": {"value": "핑크", "status": "extracted", "evidence": [], "reasons": []},
        "size": {"value": "F", "status": "extracted", "evidence": [], "reasons": []},
        "quantity": {"value": 1, "status": "extracted", "evidence": [], "reasons": []},
    }
    base.update(overrides)
    return base


class AutoConfirmGateTests(unittest.TestCase):
    def test_extracted_fields_with_supplier_are_auto(self) -> None:
        result = validate_product_row(
            fields=_fields(),
            row_candidate_status="candidate",
            is_product_row_candidate=True,
            supplier_confirmed=True,
            size_not_applicable=True,
        )
        self.assertEqual(result["decision"], "auto_confirmable")
        self.assertTrue(result["auto_confirmable"])

    def test_missing_quantity_is_review(self) -> None:
        result = validate_product_row(
            fields=_fields(
                quantity={"value": None, "status": "missing", "evidence": [], "reasons": []}
            ),
            row_candidate_status="candidate",
            is_product_row_candidate=True,
            supplier_confirmed=True,
            size_not_applicable=True,
        )
        self.assertEqual(result["decision"], "review_required")
        self.assertIn("quantity_not_available_for_receive", result["review_reasons"])

    def test_sale_positive_qty_not_forced_review(self) -> None:
        result = classify_row_type(
            combined_text="기모뉴끔OPS 핑크 1",
            fields=_fields(),
            raw_texts=["기모뉴끔OPS", "1"],
        )
        self.assertEqual(result["row_type"], "sale")
        self.assertFalse(result["review_required"])

    def test_product_name_similarity(self) -> None:
        self.assertEqual(product_name_score("기모뉴끔OPS", "기모뉴끔OPS"), 1.0)
        self.assertGreaterEqual(product_name_score("기모 뉴끔 OPS", "기모뉴끔OPS"), 0.92)


if __name__ == "__main__":
    unittest.main()
