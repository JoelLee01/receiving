from __future__ import annotations

import json
import unittest
from copy import deepcopy
from pathlib import Path
from typing import Any

from app.ocr_product_rows import generate_product_row_candidates
from app.ocr_rows import structure_ocr_rows


PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = PROJECT_ROOT / "continuation" / "fixtures" / "ocr-product-rows-v1.json"


class OCRRowStructureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        cls.documents = {document["document_id"]: document for document in cls.fixture["documents"]}
        cls.pages: dict[str, dict[str, Any]] = {}
        for document_id, document in cls.documents.items():
            path = PROJECT_ROOT / document["ocr_page_json_path"]
            cls.pages[document_id] = json.loads(path.read_text(encoding="utf-8"))

    def test_all_fixture_rows_are_preserved_as_visual_candidates(self) -> None:
        self.assertEqual(len(self.fixture["cases"]), 7)
        for case in self.fixture["cases"]:
            with self.subTest(test_id=case["test_id"]):
                candidates = structure_ocr_rows(self.pages[case["document_id"]])
                expected_ids = case["row_linkage_test"]["expected_row_item_ids"]
                matching = [
                    candidate
                    for candidate in candidates
                    if candidate["source_item_ids"] == expected_ids
                ]
                self.assertEqual(len(matching), 1)

        for document_id, page in self.pages.items():
            with self.subTest(document_id=document_id):
                assigned_ids = [
                    item_id
                    for candidate in structure_ocr_rows(page)
                    for item_id in candidate["source_item_ids"]
                ]
                source_ids = [item["item_id"] for item in page["items"]]
                self.assertEqual(len(assigned_ids), len(set(assigned_ids)))
                self.assertEqual(set(assigned_ids), set(source_ids))

    def test_item_text_and_coordinates_are_preserved(self) -> None:
        for case in self.fixture["cases"]:
            with self.subTest(test_id=case["test_id"]):
                page = self.pages[case["document_id"]]
                candidates = structure_ocr_rows(page)
                expected_ids = case["row_linkage_test"]["expected_row_item_ids"]
                candidate = next(
                    item for item in candidates if item["source_item_ids"] == expected_ids
                )
                page_items = {item["item_id"]: item for item in page["items"]}

                self.assertEqual(
                    candidate["raw_texts"],
                    [page_items[item_id]["text"] for item_id in expected_ids],
                )
                self.assertEqual(
                    candidate["combined_text"],
                    " ".join(text for text in candidate["raw_texts"] if text),
                )
                self.assertEqual(candidate["source_page"]["run_id"], page["run_id"])
                self.assertEqual(candidate["source_page"]["document_id"], page["document_id"])
                self.assertEqual(
                    [source["bbox"] for source in candidate["source_coordinates"]],
                    [page_items[item_id]["bbox"] for item_id in expected_ids],
                )
                self.assertEqual(
                    [source["polygon"] for source in candidate["source_coordinates"]],
                    [page_items[item_id]["polygon"] for item_id in expected_ids],
                )

    def test_fragmented_text_stays_linked_to_its_visual_row_only(self) -> None:
        page = self.pages["3014c9c7-773a-4b4b-a6c8-a806cb0de43f"]
        candidates = structure_ocr_rows(page)
        cases = {
            "cotton-copy2-sale-01": [57, 58, 59, 60, 61],
            "cotton-copy2-sale-02": [62, 63, 64, 65, 66, 67],
        }
        matched: list[set[int]] = []
        for test_id, expected_ids in cases.items():
            with self.subTest(test_id=test_id):
                candidate = next(
                    item for item in candidates if item["source_item_ids"] == expected_ids
                )
                matched.append(set(candidate["source_item_ids"]))
                self.assertEqual(
                    candidate["raw_texts"],
                    [
                        source["text"]
                        for source in sorted(
                            (item for item in page["items"] if item["item_id"] in expected_ids),
                            key=lambda item: (item["bbox"][0], item["bbox"][1], item["item_id"]),
                        )
                    ],
                )
        self.assertTrue(matched[0].isdisjoint(matched[1]))

    def test_candidates_are_never_auto_confirmed(self) -> None:
        for document_id, page in self.pages.items():
            with self.subTest(document_id=document_id):
                candidates = structure_ocr_rows(page)
                self.assertTrue(candidates)
                for candidate in candidates:
                    self.assertEqual(candidate["structure_status"], "review_required")
                    self.assertIn(
                        "product_row_semantics_unconfirmed",
                        candidate["review_reasons"],
                    )

    def test_product_candidates_preserve_band_results_and_fixture_rows(self) -> None:
        for document_id, page in self.pages.items():
            with self.subTest(document_id=document_id):
                original_bands = structure_ocr_rows(page)
                candidates = generate_product_row_candidates(page)
                expected_candidate_groups = {
                    tuple(case["row_linkage_test"]["expected_row_item_ids"])
                    for case in self.fixture["cases"]
                    if case["document_id"] == document_id
                }
                actual_candidate_groups = {
                    tuple(candidate["source_item_ids"])
                    for candidate in candidates
                    if candidate["is_product_row_candidate"] is True
                }

                self.assertEqual(len(candidates), len(original_bands))
                self.assertEqual(
                    [candidate["band_grouping"] for candidate in candidates],
                    original_bands,
                )
                # Adjacent-band linking may attach a neighboring price band, so
                # fixture item-id sets must be covered (equal or absorbed into a
                # larger candidate), and extra candidates are allowed.
                for expected in expected_candidate_groups:
                    self.assertTrue(
                        any(
                            set(expected).issubset(set(actual))
                            for actual in actual_candidate_groups
                        ),
                        msg=f"fixture row {expected} not covered by {actual_candidate_groups}",
                    )
                assigned_ids = [
                    item_id
                    for candidate in candidates
                    for item_id in candidate["source_item_ids"]
                ]
                self.assertEqual(len(assigned_ids), len(set(assigned_ids)))
                self.assertEqual(set(assigned_ids), {item["item_id"] for item in page["items"]})

        for case in self.fixture["cases"]:
            with self.subTest(test_id=case["test_id"]):
                candidates = generate_product_row_candidates(
                    self.pages[case["document_id"]]
                )
                expected_ids = case["row_linkage_test"]["expected_row_item_ids"]
                candidate = next(
                    row
                    for row in candidates
                    if set(expected_ids).issubset(set(row["source_item_ids"]))
                    and row["is_product_row_candidate"] is True
                )
                self.assertEqual(candidate["row_candidate_status"], "candidate")
                self.assertTrue(candidate["review_required"])
                self.assertIn(
                    "quantity_price_roles_unconfirmed",
                    candidate["review_reasons"],
                )
                self.assertIn(
                    "sale_return_context_unconfirmed",
                    candidate["review_reasons"],
                )

    def test_summary_rows_are_retained_as_non_product_review_candidates(self) -> None:
        page = {
            "page": 1,
            "items": [
                {"item_id": 1, "text": "판매소계---", "bbox": [0, 0, 120, 30]},
                {"item_id": 2, "text": "반품소계", "bbox": [0, 70, 100, 100]},
                {"item_id": 3, "text": "총합계", "bbox": [0, 140, 80, 170]},
            ],
        }

        candidates = generate_product_row_candidates(page)

        self.assertEqual(len(candidates), 3)
        for candidate in candidates:
            with self.subTest(text=candidate["combined_text"]):
                self.assertIs(candidate["is_product_row_candidate"], False)
                self.assertEqual(candidate["row_candidate_status"], "non_product")
                self.assertTrue(candidate["review_required"])
                self.assertIn("subtotal_or_total_text", candidate["review_reasons"])

    def test_misong_receipt_and_dashed_sale_summary_are_not_products(self) -> None:
        page = {
            "page": 1,
            "items": [
                {"item_id": 1, "text": "미송접수 1품 1 20,000", "bbox": [0, 0, 220, 24]},
                {"item_id": 2, "text": "--- 판매--- 2품 5 100,000", "bbox": [0, 40, 260, 64]},
                {"item_id": 3, "text": "온라인겹제: 120,000", "bbox": [0, 80, 200, 104]},
            ],
        }
        candidates = generate_product_row_candidates(page)
        self.assertEqual(len(candidates), 3)
        for candidate in candidates:
            with self.subTest(text=candidate["combined_text"]):
                self.assertNotEqual(candidate["row_candidate_status"], "candidate")

    def test_uncertain_and_fragmented_rows_require_review(self) -> None:
        page = {
            "page": 1,
            "items": [
                {"item_id": 1, "text": "매니 니트", "bbox": [10, 0, 100, 20]},
                {"item_id": 2, "text": "폴라OPS/베이지/F", "bbox": [105, 0, 250, 20]},
                {"item_id": 3, "text": "20,000", "bbox": [260, 2, 330, 22]},
                {"item_id": 4, "text": "공급처 확인", "bbox": [10, 100, 120, 120]},
            ],
        }

        candidates = generate_product_row_candidates(page)
        fragmented = next(row for row in candidates if row["source_item_ids"] == [1, 2, 3])
        uncertain = next(row for row in candidates if row["source_item_ids"] == [4])

        self.assertIs(fragmented["is_product_row_candidate"], True)
        self.assertIn(
            "multiple_text_regions_may_include_fragments",
            fragmented["review_reasons"],
        )
        self.assertEqual(
            [coordinate["item_id"] for coordinate in fragmented["source_coordinates"]],
            [1, 2, 3],
        )
        self.assertIsNone(uncertain["is_product_row_candidate"])
        self.assertEqual(uncertain["row_candidate_status"], "uncertain")
        self.assertIn("row_type_unclassified", uncertain["review_reasons"])
        self.assertTrue(all(row["review_required"] for row in candidates))

    def test_overlapping_bands_are_marked_for_review(self) -> None:
        page = {
            "page": 1,
            "items": [
                {"item_id": 1, "text": "상품A/핑크", "bbox": [0, 0, 100, 60]},
                {"item_id": 2, "text": "상품B/블랙", "bbox": [0, 50, 100, 70]},
                {"item_id": 3, "text": "상단", "bbox": [0, 200, 30, 220]},
            ],
        }

        candidates = generate_product_row_candidates(page)
        first = next(row for row in candidates if row["source_item_ids"] == [1])
        second = next(row for row in candidates if row["source_item_ids"] == [2])

        self.assertIn("overlapping_band_bboxes", first["review_reasons"])
        self.assertIn("overlapping_band_bboxes", second["review_reasons"])

    def test_input_data_is_not_mutated_and_results_are_deterministic(self) -> None:
        for document_id, page in self.pages.items():
            with self.subTest(document_id=document_id):
                before = deepcopy(page)
                first_result = structure_ocr_rows(page)
                second_result = structure_ocr_rows(page)
                self.assertEqual(page, before)
                self.assertEqual(first_result, second_result)
                self.assertEqual(
                    generate_product_row_candidates(page),
                    generate_product_row_candidates(page),
                )

    def test_invalid_bbox_is_retained_as_a_review_candidate(self) -> None:
        page = {
            "page": 1,
            "items": [
                {"item_id": 1, "text": "valid", "bbox": [0, 0, 20, 30], "polygon": []},
                {"item_id": 2, "text": "unknown position", "bbox": [10, 10, 10, 20], "polygon": []},
            ],
        }
        before = deepcopy(page)

        candidates = structure_ocr_rows(page)

        self.assertEqual(page, before)
        invalid_candidate = next(
            candidate for candidate in candidates if candidate["source_item_ids"] == [2]
        )
        self.assertIsNone(invalid_candidate["bbox"])
        self.assertIn("invalid_or_missing_bbox", invalid_candidate["review_reasons"])


if __name__ == "__main__":
    unittest.main()
