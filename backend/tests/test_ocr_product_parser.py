from __future__ import annotations

import json
import re
import unittest
from copy import deepcopy
from pathlib import Path
from typing import Any

from app.ocr_product_parser import parse_product_row_candidate
from app.ocr_product_rows import generate_product_row_candidates


PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = PROJECT_ROOT / "continuation" / "fixtures" / "ocr-product-rows-v1.json"


def _candidate(items: list[tuple[int, str, list[int]]]) -> dict[str, Any]:
    return {
        "row_id": "test-row",
        "source_item_ids": [item_id for item_id, _, _ in items],
        "raw_texts": [text for _, text, _ in items],
        "source_coordinates": [
            {"item_id": item_id, "bbox": bbox, "polygon": []}
            for item_id, _, bbox in items
        ],
        "is_product_row_candidate": True,
        "row_candidate_status": "candidate",
        "review_required": True,
        "review_reasons": ["candidate_not_confirmed_as_product_row"],
    }


class OCRProductParserTests(unittest.TestCase):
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

    def test_all_seven_fixture_rows_parse_with_source_evidence(self) -> None:
        expected_statuses = {
            "banana-row-01": ("extracted", "extracted", "missing", "missing"),
            "cotton-copy1-sale-01": ("extracted", "extracted", "missing", "missing"),
            "cotton-copy1-sale-02": ("extracted", "extracted", "extracted", "extracted"),
            "cotton-copy2-sale-01": ("uncertain", "uncertain", "missing", "extracted"),
            "cotton-copy2-sale-02": ("uncertain", "extracted", "extracted", "extracted"),
            "cotton-copy2-return-01": ("extracted", "uncertain", "extracted", "extracted"),
            "cotton-copy2-return-02": ("extracted", "extracted", "extracted", "extracted"),
        }
        field_names = ("product_name", "color", "size", "quantity")

        self.assertEqual(len(self.fixture["cases"]), 7)
        for case in self.fixture["cases"]:
            with self.subTest(test_id=case["test_id"]):
                candidate = self._find_candidate(case)
                before = deepcopy(candidate)
                parsed = parse_product_row_candidate(candidate)

                self.assertEqual(parsed["row_id"], candidate["row_id"])
                self.assertEqual(parsed["source_item_ids"], candidate["source_item_ids"])
                self.assertEqual(parsed["raw_texts"], candidate["raw_texts"])
                self.assertEqual(candidate, before)
                self.assertTrue(parsed["review_required"])
                self.assertIn(
                    "field_values_not_verified_against_source",
                    parsed["review_reasons"],
                )
                self.assertEqual(
                    tuple(parsed["fields"][name]["status"] for name in field_names),
                    expected_statuses[case["test_id"]],
                )

                for field_name in field_names:
                    observed = case["ocr_observed"]["fields"][field_name]
                    parsed_field = parsed["fields"][field_name]
                    parsed_value = parsed_field["value"]
                    observed_value = observed["candidate_value"]
                    if field_name == "product_name" and isinstance(parsed_value, str):
                        self.assertEqual(
                            re.sub(r"\s+", "", parsed_value),
                            re.sub(r"\s+", "", observed_value),
                        )
                    else:
                        self.assertEqual(parsed_value, observed_value)
                    evidence_ids = {
                        item["item_id"] for item in parsed_field["evidence"]
                    }
                    self.assertTrue(
                        evidence_ids.issubset(set(candidate["source_item_ids"]))
                    )
                    if parsed_field["status"] == "extracted":
                        self.assertTrue(evidence_ids)

    def test_attached_english_color_and_missing_size(self) -> None:
        candidate = _candidate(
            [
                (1, "SummerTop/beige", [10, 0, 120, 20]),
                (2, "10,000", [130, 0, 190, 20]),
                (3, "2", [240, 0, 250, 20]),
                (4, "20,000", [320, 0, 390, 20]),
            ]
        )

        parsed = parse_product_row_candidate(candidate)
        fields = parsed["fields"]

        self.assertEqual(fields["product_name"]["value"], "SummerTop")
        self.assertEqual(fields["product_name"]["status"], "extracted")
        self.assertEqual(fields["color"]["value"], "베이지")
        self.assertEqual(fields["color"]["status"], "extracted")
        self.assertIsNone(fields["size"]["value"])
        self.assertEqual(fields["size"]["status"], "missing")
        self.assertEqual(fields["quantity"]["value"], 2)
        self.assertEqual(fields["quantity"]["status"], "extracted")

    def test_quantity_uses_location_between_two_money_items(self) -> None:
        candidate = _candidate(
            [
                (1, "Dress/Black/F", [10, 0, 110, 20]),
                (2, "20,000", [130, 0, 190, 20]),
                (3, "-1", [240, 0, 260, 20]),
                (4, "-20,000", [320, 0, 400, 20]),
            ]
        )

        quantity = parse_product_row_candidate(candidate)["fields"]["quantity"]

        self.assertEqual(quantity["value"], -1)
        self.assertEqual(quantity["status"], "extracted")
        self.assertEqual([item["item_id"] for item in quantity["evidence"]], [3])

    def test_multiple_numbers_remain_uncertain(self) -> None:
        candidate = _candidate(
            [
                (1, "Dress/black/F", [10, 0, 110, 20]),
                (2, "20,000", [130, 0, 190, 20]),
                (3, "1", [220, 0, 230, 20]),
                (4, "2", [260, 0, 270, 20]),
                (5, "40,000", [320, 0, 400, 20]),
            ]
        )

        quantity = parse_product_row_candidate(candidate)["fields"]["quantity"]

        self.assertIsNone(quantity["value"])
        self.assertEqual(quantity["status"], "uncertain")
        self.assertEqual(
            [item["item_id"] for item in quantity["evidence"]],
            [3, 4],
        )

    def test_fragmented_product_name_and_color_abbreviation_need_review(self) -> None:
        fragmented = _candidate(
            [
                (1, "린넨", [10, 0, 40, 20]),
                (2, "원피스/beige/F", [42, 0, 160, 20]),
                (3, "20,000", [180, 0, 230, 20]),
                (4, "1", [280, 0, 300, 20]),
                (5, "20,000", [350, 0, 410, 20]),
            ]
        )
        abbreviated = _candidate(
            [
                (1, "Dress/BK/F", [10, 0, 110, 20]),
                (2, "20,000", [130, 0, 190, 20]),
                (3, "1", [240, 0, 260, 20]),
                (4, "20,000", [320, 0, 400, 20]),
            ]
        )

        fragmented_result = parse_product_row_candidate(fragmented)["fields"]
        abbreviated_result = parse_product_row_candidate(abbreviated)["fields"]

        self.assertEqual(fragmented_result["product_name"]["value"], "린넨 원피스")
        self.assertEqual(fragmented_result["product_name"]["status"], "uncertain")
        self.assertEqual(
            [item["item_id"] for item in fragmented_result["product_name"]["evidence"]],
            [1, 2],
        )
        self.assertEqual(fragmented_result["color"]["value"], "베이지")
        self.assertEqual(fragmented_result["size"]["value"], "F")
        self.assertEqual(abbreviated_result["color"]["value"], "블랙")
        self.assertEqual(abbreviated_result["color"]["status"], "extracted")
        self.assertEqual(abbreviated_result["size"]["value"], "F")

    def test_single_integer_near_price_is_quantity_for_printed_forms(self) -> None:
        candidate = _candidate(
            [
                (1, "Tee/핑크", [10, 0, 100, 20]),
                (2, "1", [180, 0, 190, 20]),
                (3, "20,000", [320, 0, 400, 20]),
            ]
        )

        quantity = parse_product_row_candidate(candidate)["fields"]["quantity"]

        self.assertEqual(quantity["value"], 1)
        self.assertEqual(quantity["status"], "extracted")
        self.assertEqual([item["item_id"] for item in quantity["evidence"]], [2])

    def test_misong_marker_stripped_and_color_aliases_resolve(self) -> None:
        candidate = _candidate(
            [
                (1, "※사르니트세트/블랙", [10, 0, 160, 20]),
                (2, "25,000", [180, 0, 240, 20]),
                (3, "1 2026-12-10", [280, 0, 400, 20]),
                (4, "25,000", [420, 0, 480, 20]),
            ]
        )
        parsed = parse_product_row_candidate(candidate)
        fields = parsed["fields"]
        self.assertEqual(fields["product_name"]["value"], "사르니트세트")
        self.assertEqual(fields["product_name"]["status"], "extracted")
        self.assertEqual(fields["color"]["value"], "블랙")
        self.assertEqual(fields["quantity"]["value"], 1)
        self.assertIn("※", "".join(parsed["misong_markers"]))

    def test_equal_unit_and_total_infers_quantity_one(self) -> None:
        candidate = _candidate(
            [
                (1, "루즈핏라운드넥/BE", [10, 0, 160, 20]),
                (2, "16,000", [180, 0, 240, 20]),
                (3, "16,000", [320, 0, 390, 20]),
            ]
        )
        fields = parse_product_row_candidate(candidate)["fields"]
        self.assertEqual(fields["color"]["value"], "베이지")
        self.assertEqual(fields["quantity"]["value"], 1)
        self.assertEqual(fields["quantity"]["status"], "extracted")

    def test_unit_times_qty_equals_total_corrects_wrong_qty_token(self) -> None:
        # 단가 24,000 × 수량 14 = 총액 336,000 — wrong mid token 2 is corrected.
        candidate = _candidate(
            [
                (1, "세라원피스(LE-2201)/블랙", [10, 0, 200, 20]),
                (2, "24,000", [220, 0, 300, 20]),
                (3, "2", [320, 0, 340, 20]),
                (4, "336,000", [360, 0, 460, 20]),
            ]
        )
        quantity = parse_product_row_candidate(candidate)["fields"]["quantity"]
        self.assertEqual(quantity["value"], 14)
        self.assertEqual(quantity["status"], "extracted")
        self.assertTrue(
            any("unit" in reason and "total" in reason for reason in quantity["reasons"])
        )

    def test_garbled_unit_price_24_0i_recovers_qty_via_total(self) -> None:
        # Real 이레 slip: 24,0i OCR litter + 14 + 336,000 → unit 24000, qty 14.
        candidate = _candidate(
            [
                (1, "세라원피스(LE-2201)/블", [19, 594, 339, 625]),
                (2, "24,0i", [266, 618, 354, 651]),
                (3, "14", [399, 618, 434, 651]),
                (4, "336,000", [478, 616, 581, 654]),
            ]
        )
        fields = parse_product_row_candidate(candidate)["fields"]
        self.assertEqual(fields["quantity"]["value"], 14)
        self.assertEqual(fields["color"]["value"], "블랙")
        self.assertEqual(fields["color"]["status"], "extracted")
        self.assertTrue(
            any("unit" in r and "total" in r for r in fields["quantity"]["reasons"])
        )

    def test_jammyjoo_total_20_0p0_corrects_spurious_qty_7(self) -> None:
        # 재미주: 단가 20,000 + 오탐 수량 7 + 총액 20,0p0 → 총액 20,000, 수량 1.
        candidate = _candidate(
            [
                (1, "8184", [10, 0, 50, 20]),
                (2, "보카시ops/블랙/F", [60, 0, 200, 20]),
                (3, "20,000", [220, 0, 300, 20]),
                (4, "7", [320, 0, 340, 20]),
                (5, "20,0p0", [360, 0, 440, 20]),
            ]
        )
        quantity = parse_product_row_candidate(candidate)["fields"]["quantity"]
        self.assertEqual(quantity["value"], 1)
        self.assertTrue(
            any("unit" in r and "total" in r for r in quantity["reasons"])
        )

    def test_qty_with_garbled_ocr_date_026_12_15(self) -> None:
        # 라원: 수량칸 "1 026-12-15" (2026 → 026) → qty 1, pending 방지.
        candidate = _candidate(
            [
                (1, "테디점프수트/카키브라운", [10, 0, 200, 20]),
                (2, "31,000", [220, 0, 300, 20]),
                (3, "1 026-12-15", [320, 0, 420, 20]),
            ]
        )
        quantity = parse_product_row_candidate(candidate)["fields"]["quantity"]
        self.assertEqual(quantity["value"], 1)
        self.assertEqual(quantity["status"], "extracted")

    def test_mangled_free_size_rtae_keeps_color_extracted(self) -> None:
        # 라원: FREE → R타E 오인식이 색상을 uncertain으로 만들지 않아야 auto 입고 가능.
        candidate = _candidate(
            [
                (1, "테디점프수트/카키브라운/R타E", [10, 0, 240, 20]),
                (2, "31,000", [260, 0, 330, 20]),
                (3, "1 026-12-15", [350, 0, 460, 20]),
                (4, "31,000", [480, 0, 550, 20]),
            ]
        )
        parsed = parse_product_row_candidate(candidate)
        fields = parsed["fields"]
        self.assertEqual(fields["product_name"]["value"], "테디점프수트")
        self.assertEqual(fields["color"]["value"], "카키브라운")
        self.assertEqual(fields["color"]["status"], "extracted")
        self.assertEqual(fields["size"]["value"], "FREE")
        self.assertEqual(fields["quantity"]["value"], 1)
        self.assertEqual(parsed.get("unassigned_option_tokens"), [])

    def test_truncated_unit_15_00_does_not_infer_qty_10(self) -> None:
        # 이레: 배색브이넥니트(2423)/BK 15,00 /1 15,000 → qty 1, not 15000/1500=10.
        candidate = _candidate(
            [
                (1, "배색브이넥니트(2423)/BK", [19, 0, 300, 20]),
                (2, "15,00", [320, 0, 380, 20]),
                (3, "1", [400, 0, 420, 20]),
                (4, "15,000", [440, 0, 520, 20]),
            ]
        )
        fields = parse_product_row_candidate(candidate)["fields"]
        self.assertEqual(fields["quantity"]["value"], 1)

    def test_truncated_unit_22_00_missing_qty_infers_1(self) -> None:
        # 이레: 루즈핏.../BK 22,00 22,000 (수량 칸 OCR 누락) → pad to 22,000 → qty 1.
        candidate = _candidate(
            [
                (1, "루즈핏라운드넥원피스(LE2326)/BK", [19, 0, 300, 20]),
                (2, "22,00", [320, 0, 380, 20]),
                (3, "22,000", [440, 0, 520, 20]),
            ]
        )
        fields = parse_product_row_candidate(candidate)["fields"]
        self.assertEqual(fields["quantity"]["value"], 1)

    def test_slash_qty_and_trailing_d_money_ami_beige_pants(self) -> None:
        # 아미: 마인브이바지SET/베이지/F 34,000 /2 68,00d → qty 2.
        candidate = _candidate(
            [
                (1, "마인브이바지SET/베이지/F", [19, 0, 300, 20]),
                (2, "34,000", [320, 0, 390, 20]),
                (3, "/2", [400, 0, 430, 20]),
                (4, "68,00d", [440, 0, 530, 20]),
            ]
        )
        fields = parse_product_row_candidate(candidate)["fields"]
        self.assertEqual(fields["quantity"]["value"], 2)
        self.assertEqual(fields["color"]["value"], "베이지")

    def test_missing_fields_and_non_candidate_input_are_explicit(self) -> None:
        candidate = _candidate([(1, "Tee/핑크", [10, 0, 100, 20])])
        parsed = parse_product_row_candidate(candidate)

        self.assertEqual(parsed["fields"]["product_name"]["status"], "extracted")
        self.assertEqual(parsed["fields"]["color"]["status"], "extracted")
        self.assertEqual(parsed["fields"]["size"]["status"], "missing")
        self.assertEqual(parsed["fields"]["quantity"]["status"], "missing")
        with self.assertRaisesRegex(ValueError, "Only confirmed product-row candidates"):
            parse_product_row_candidate(
                {**candidate, "is_product_row_candidate": None}
            )

    def test_style_code_m_plus_and_garbled_ivory_are_separated(self) -> None:
        # 재미주: "8184 M+ 보카시ops/아어/F" → 상품명에서 M+ 분리, 아어=아이보리.
        candidate = _candidate(
            [
                (1, "8184 M+ 보카시ops/아어/F", [5, 10, 335, 40]),
                (2, "20,000", [340, 10, 410, 40]),
                (3, "1", [420, 10, 440, 40]),
                (4, "20,000", [450, 10, 520, 40]),
            ]
        )
        parsed = parse_product_row_candidate(candidate)
        self.assertIn("M+", parsed["misong_markers"])
        self.assertNotIn("M+", parsed["fields"]["product_name"]["value"] or "")
        self.assertIn("보카시", parsed["fields"]["product_name"]["value"] or "")
        self.assertEqual(parsed["fields"]["color"]["value"], "아이보리")
        self.assertEqual(parsed["fields"]["quantity"]["value"], 1)

    def test_input_is_not_mutated_and_results_are_deterministic(self) -> None:
        case = self.fixture["cases"][0]
        candidate = self._find_candidate(case)
        before = deepcopy(candidate)

        first = parse_product_row_candidate(candidate)
        second = parse_product_row_candidate(candidate)

        self.assertEqual(candidate, before)
        self.assertEqual(first, second)
        self.assertEqual(first["source_coordinates"], candidate["source_coordinates"])


if __name__ == "__main__":
    unittest.main()
