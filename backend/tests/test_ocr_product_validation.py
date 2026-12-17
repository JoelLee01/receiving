from __future__ import annotations

import json
import unittest
from copy import deepcopy
from pathlib import Path
from typing import Any

from app.ocr_product_parser import parse_product_row_candidate
from app.ocr_product_rows import generate_product_row_candidates
from app.ocr_product_validation import validate_product_row


PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = PROJECT_ROOT / "continuation" / "fixtures" / "ocr-product-rows-v1.json"


def _extracted_fields() -> dict[str, Any]:
    return {
        "product_name": {
            "value": "테스트OPS",
            "status": "extracted",
            "evidence": [{"item_id": 1, "text": "테스트OPS/핑크/F"}],
            "reasons": [],
        },
        "color": {
            "value": "핑크",
            "status": "extracted",
            "evidence": [{"item_id": 1, "text": "테스트OPS/핑크/F"}],
            "reasons": [],
        },
        "size": {
            "value": "F",
            "status": "extracted",
            "evidence": [{"item_id": 1, "text": "테스트OPS/핑크/F"}],
            "reasons": [],
        },
        "quantity": {
            "value": 1,
            "status": "extracted",
            "evidence": [{"item_id": 2, "text": "1"}],
            "reasons": [],
        },
    }


class OCRProductValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        cls.documents = {
            document["document_id"]: document for document in cls.fixture["documents"]
        }
        cls.pages: dict[str, dict[str, Any]] = {
            document_id: json.loads(
                (PROJECT_ROOT / document["ocr_page_json_path"]).read_text(
                    encoding="utf-8"
                )
            )
            for document_id, document in cls.documents.items()
        }

    def _find_candidate(self, case: dict[str, Any]) -> dict[str, Any]:
        rows = generate_product_row_candidates(self.pages[case["document_id"]])
        expected_ids = case["row_linkage_test"]["expected_row_item_ids"]
        return next(row for row in rows if row["source_item_ids"] == expected_ids)

    def test_fixture_product_rows_are_never_auto_confirmed(self) -> None:
        self.assertEqual(len(self.fixture["cases"]), 7)
        for case in self.fixture["cases"]:
            with self.subTest(test_id=case["test_id"]):
                candidate = self._find_candidate(case)
                before = deepcopy(candidate)
                parsed = parse_product_row_candidate(candidate)
                validation = validate_product_row(
                    fields=parsed["fields"],
                    row_candidate_status=candidate["row_candidate_status"],
                    is_product_row_candidate=candidate["is_product_row_candidate"],
                    supplier_confirmed=False,
                    source_verified=False,
                    existing_review_reasons=parsed["review_reasons"],
                )

                self.assertEqual(candidate, before)
                # Fixtures still expect non-auto without supplier confirmation.
                self.assertFalse(validation["auto_confirmable"])
                self.assertTrue(validation["review_required"])
                self.assertIn("supplier_not_confirmed", validation["review_reasons"])
                self.assertNotIn(
                    "field_values_not_verified_against_source",
                    validation["review_reasons"],
                )

    def test_missing_required_fields_are_listed(self) -> None:
        fields = _extracted_fields()
        fields["quantity"] = {
            "value": None,
            "status": "missing",
            "evidence": [],
            "reasons": ["quantity_not_detected_in_ocr_text"],
        }
        fields["size"] = {
            "value": None,
            "status": "missing",
            "evidence": [],
            "reasons": ["not_found_in_ocr_text"],
        }

        validation = validate_product_row(
            fields=fields,
            row_candidate_status="candidate",
            is_product_row_candidate=True,
        )

        self.assertEqual(validation["decision"], "review_required")
        issue_fields = {issue["field"] for issue in validation["required_field_issues"]}
        self.assertEqual(issue_fields, {"size", "quantity"})
        self.assertIn("quantity_required_field_missing", validation["review_reasons"])
        self.assertIn("size_required_field_missing", validation["review_reasons"])

    def test_non_product_rows_are_blocked(self) -> None:
        validation = validate_product_row(
            fields=None,
            row_candidate_status="non_product",
            is_product_row_candidate=False,
            existing_review_reasons=["summary_or_header_text"],
        )

        self.assertEqual(validation["decision"], "blocked")
        self.assertFalse(validation["auto_confirmable"])
        self.assertTrue(validation["review_required"])
        self.assertIn(
            "row_not_classified_as_product_candidate",
            validation["review_reasons"],
        )

    def test_uncertain_rows_remain_review_required(self) -> None:
        validation = validate_product_row(
            fields=None,
            row_candidate_status="uncertain",
            is_product_row_candidate=None,
        )

        self.assertEqual(validation["decision"], "review_required")
        self.assertIn("product_row_boundary_uncertain", validation["review_reasons"])

    def test_auto_confirmable_with_supplier_and_extracted_fields(self) -> None:
        fields = _extracted_fields()
        without_supplier = validate_product_row(
            fields=fields,
            row_candidate_status="candidate",
            is_product_row_candidate=True,
            supplier_confirmed=False,
            source_verified=False,
            size_not_applicable=True,
        )
        complete = validate_product_row(
            fields=fields,
            row_candidate_status="candidate",
            is_product_row_candidate=True,
            supplier_confirmed=True,
            source_verified=False,
            size_not_applicable=True,
        )

        self.assertEqual(without_supplier["decision"], "review_required")
        self.assertFalse(without_supplier["auto_confirmable"])
        self.assertEqual(complete["decision"], "auto_confirmable")
        self.assertTrue(complete["auto_confirmable"])
        self.assertFalse(complete["review_required"])
        self.assertEqual(complete["required_field_issues"], [])
        self.assertNotIn(
            "field_values_not_verified_against_source",
            complete["review_reasons"],
        )

    def test_size_not_applicable_is_opt_in_only(self) -> None:
        fields = _extracted_fields()
        fields["size"] = {
            "value": None,
            "status": "missing",
            "evidence": [],
            "reasons": ["not_found_in_ocr_text"],
        }

        default_rule = validate_product_row(
            fields=fields,
            row_candidate_status="candidate",
            is_product_row_candidate=True,
            supplier_confirmed=True,
            source_verified=True,
            size_not_applicable=False,
        )
        approved_rule = validate_product_row(
            fields=fields,
            row_candidate_status="candidate",
            is_product_row_candidate=True,
            supplier_confirmed=True,
            source_verified=True,
            size_not_applicable=True,
        )

        self.assertEqual(default_rule["decision"], "review_required")
        self.assertEqual(approved_rule["decision"], "auto_confirmable")


if __name__ == "__main__":
    unittest.main()
