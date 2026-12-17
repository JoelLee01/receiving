from __future__ import annotations

import unittest

from app.ocr_product_parser import parse_product_row_candidate
from app.ocr_product_rows import generate_product_row_candidates
from app.order_match import _option_soft_compatible
from app.color_aliases import color_match_key, resolve_color


class AdjacentBandLinkTests(unittest.TestCase):
    def test_name_and_price_on_separate_bands_link(self) -> None:
        page = {
            "page": 1,
            "items": [
                {"item_id": 1, "text": "베리롱R원피스", "bbox": [10, 100, 180, 120]},
                {"item_id": 2, "text": "22,000", "bbox": [200, 128, 260, 148]},
                {"item_id": 3, "text": "1", "bbox": [270, 128, 290, 148]},
                {"item_id": 4, "text": "22,000", "bbox": [300, 128, 360, 148]},
                {"item_id": 5, "text": "공급처 확인", "bbox": [10, 300, 120, 320]},
            ],
        }
        rows = generate_product_row_candidates(page)
        candidates = [row for row in rows if row["is_product_row_candidate"] is True]
        self.assertEqual(len(candidates), 1)
        self.assertEqual(set(candidates[0]["source_item_ids"]), {1, 2, 3, 4})
        self.assertTrue(candidates[0]["linked_band_row_ids"])
        parsed = parse_product_row_candidate(candidates[0])
        self.assertEqual(parsed["fields"]["product_name"]["value"], "베리롱R원피스")
        self.assertEqual(parsed["fields"]["quantity"]["value"], 1)

    def test_two_named_product_rows_are_not_merged(self) -> None:
        page = {
            "page": 1,
            "items": [
                {"item_id": 1, "text": "상품A/블랙/F", "bbox": [10, 40, 160, 60]},
                {"item_id": 2, "text": "20,000", "bbox": [180, 40, 240, 60]},
                {"item_id": 3, "text": "1", "bbox": [250, 40, 270, 60]},
                {"item_id": 4, "text": "20,000", "bbox": [280, 40, 340, 60]},
                {"item_id": 5, "text": "상품B/핑크/F", "bbox": [10, 90, 160, 110]},
                {"item_id": 6, "text": "18,000", "bbox": [180, 90, 240, 110]},
                {"item_id": 7, "text": "1", "bbox": [250, 90, 270, 110]},
                {"item_id": 8, "text": "18,000", "bbox": [280, 90, 340, 110]},
            ],
        }
        rows = generate_product_row_candidates(page)
        candidates = [row for row in rows if row["is_product_row_candidate"] is True]
        self.assertEqual(len(candidates), 2)
        names = {
            parse_product_row_candidate(row)["fields"]["product_name"]["value"]
            for row in candidates
        }
        self.assertEqual(names, {"상품A", "상품B"})

    def test_slash_optional_same_band_is_candidate(self) -> None:
        page = {
            "page": 1,
            "items": [
                {
                    "item_id": 1,
                    "text": "기모나그랑하렘세트 16,000 1 16,000",
                    "bbox": [10, 50, 400, 70],
                },
            ],
        }
        rows = generate_product_row_candidates(page)
        candidate = next(row for row in rows if row["is_product_row_candidate"] is True)
        parsed = parse_product_row_candidate(candidate)
        self.assertEqual(parsed["fields"]["product_name"]["status"], "extracted")
        self.assertIn("기모나그랑하렘세트", parsed["fields"]["product_name"]["value"])

    def test_bk_black_color_alias(self) -> None:
        self.assertEqual(resolve_color("BK블랙"), "블랙")
        self.assertEqual(color_match_key("BK블랙"), color_match_key("블랙"))
        self.assertEqual(color_match_key("BLACK"), color_match_key("블랙"))

    def test_product_with_sale_date_tail_stays_candidate(self) -> None:
        page = {
            "page": 1,
            "items": [
                {
                    "item_id": 1,
                    "text": "1729/BK/F 18,000 1 2026-12-14",
                    "bbox": [10, 40, 360, 60],
                },
            ],
        }
        rows = generate_product_row_candidates(page)
        candidates = [row for row in rows if row["is_product_row_candidate"] is True]
        self.assertEqual(len(candidates), 1)
        parsed = parse_product_row_candidate(candidates[0])
        self.assertEqual(parsed["fields"]["product_name"]["value"], "1729")

    def test_bank_and_phone_rows_are_not_candidates(self) -> None:
        page = {
            "page": 1,
            "items": [
                {
                    "item_id": 1,
                    "text": "*신한: 110-420-045545 /기혜순",
                    "bbox": [10, 40, 300, 60],
                },
                {
                    "item_id": 2,
                    "text": "02-2252-5252 /010-5521-4821",
                    "bbox": [10, 80, 280, 100],
                },
                {
                    "item_id": 3,
                    "text": "원피스/블랙 20,000 1 20,000",
                    "bbox": [10, 140, 320, 160],
                },
            ],
        }
        rows = generate_product_row_candidates(page)
        candidates = [row for row in rows if row["is_product_row_candidate"] is True]
        self.assertEqual(len(candidates), 1)
        self.assertIn("원피스", candidates[0]["combined_text"])

    def test_ops_synonym_name_score(self) -> None:
        from app.order_match import product_name_score

        self.assertGreaterEqual(
            product_name_score("로에베카라집업원피스", "로에베카라집업ops"),
            0.92,
        )

    def test_glued_name_and_price_parses(self) -> None:
        candidate = {
            "row_id": "r1",
            "source_item_ids": [1],
            "raw_texts": ["기모나그랑하렘세트16,000 2 32,000"],
            "source_coordinates": [
                {"item_id": 1, "bbox": [10, 10, 400, 30], "polygon": []}
            ],
            "is_product_row_candidate": True,
            "row_candidate_status": "candidate",
            "review_reasons": [],
        }
        parsed = parse_product_row_candidate(candidate)
        self.assertEqual(parsed["fields"]["product_name"]["value"], "기모나그랑하렘세트")
        self.assertEqual(parsed["fields"]["quantity"]["value"], 2)

    def test_name_price_links_trailing_option_band_without_name_corruption(self) -> None:
        # Mirrors 딸래미 layout: name+price+qty on one band, color/size under it.
        page = {
            "page": 1,
            "items": [
                {"item_id": 1, "text": "베리롱R원피스", "bbox": [27, 100, 209, 142]},
                {"item_id": 2, "text": "22,000", "bbox": [292, 105, 378, 138]},
                {"item_id": 3, "text": "1", "bbox": [428, 107, 443, 134]},
                {"item_id": 4, "text": "22,000", "bbox": [490, 103, 579, 138]},
                {"item_id": 5, "text": "다크브라문/F(1)", "bbox": [14, 145, 217, 182]},
                {"item_id": 6, "text": "다른상품/블랙/F", "bbox": [27, 220, 220, 250]},
                {"item_id": 7, "text": "18,000", "bbox": [292, 225, 378, 250]},
                {"item_id": 8, "text": "1", "bbox": [428, 227, 443, 248]},
                {"item_id": 9, "text": "18,000", "bbox": [490, 223, 579, 250]},
            ],
        }
        rows = generate_product_row_candidates(page)
        candidates = [row for row in rows if row["is_product_row_candidate"] is True]
        self.assertEqual(len(candidates), 2)
        primary = next(row for row in candidates if "베리롱R원피스" in row["combined_text"])
        self.assertTrue(primary.get("linked_band_row_ids"))
        parsed = parse_product_row_candidate(primary)
        self.assertEqual(parsed["fields"]["product_name"]["value"], "베리롱R원피스")
        self.assertEqual(parsed["fields"]["color"]["value"], "다크브라운")
        self.assertEqual(parsed["fields"]["size"]["value"], "F")
        self.assertEqual(parsed["fields"]["quantity"]["value"], 1)
        other = next(row for row in candidates if "다른상품" in row["combined_text"])
        other_parsed = parse_product_row_candidate(other)
        self.assertEqual(other_parsed["fields"]["product_name"]["value"], "다른상품")
        self.assertEqual(other_parsed["fields"]["color"]["value"], "블랙")

    def test_does_not_link_option_when_two_option_bands_are_ambiguous(self) -> None:
        page = {
            "page": 1,
            "items": [
                {"item_id": 1, "text": "상품A", "bbox": [10, 100, 100, 130]},
                {"item_id": 2, "text": "20,000", "bbox": [200, 105, 260, 130]},
                {"item_id": 3, "text": "1", "bbox": [270, 107, 290, 128]},
                {"item_id": 4, "text": "20,000", "bbox": [300, 105, 360, 130]},
                {"item_id": 5, "text": "블랙/F", "bbox": [10, 140, 80, 165]},
                {"item_id": 6, "text": "화이트/F", "bbox": [10, 175, 90, 200]},
            ],
        }
        rows = generate_product_row_candidates(page)
        primary = next(
            row
            for row in rows
            if row["is_product_row_candidate"] is True and "상품A" in row["combined_text"]
        )
        # Ambiguous stacked options → leave unlinked for review.
        self.assertFalse(primary.get("linked_band_row_ids"))

    def test_product_name_with_slash_options_not_option_fragment(self) -> None:
        """재미주/핫플레이스 style: name/color/size must be candidates, not option_like."""
        page = {
            "page": 1,
            "items": [
                {
                    "item_id": 1,
                    "text": "8184 보카시ops/붙랙/F",
                    "bbox": [10, 100, 220, 120],
                },
                {
                    "item_id": 2,
                    "text": "20,000 1 20,000",
                    "bbox": [10, 128, 200, 148],
                },
                {
                    "item_id": 3,
                    "text": "캐시원피스/파스템퍼플/F",
                    "bbox": [10, 200, 240, 220],
                },
                {
                    "item_id": 4,
                    "text": "22,000 - 22,000",
                    "bbox": [10, 228, 200, 248],
                },
                {
                    "item_id": 5,
                    "text": "블랙/F",
                    "bbox": [10, 300, 80, 320],
                },
            ],
        }
        rows = generate_product_row_candidates(page)
        candidates = [row for row in rows if row["is_product_row_candidate"] is True]
        texts = {row["combined_text"] for row in candidates}
        self.assertTrue(any("보카시ops" in t for t in texts))
        self.assertTrue(any("캐시원피스" in t for t in texts))
        # True option fragment alone should not become a product candidate.
        self.assertFalse(any(t.strip() == "블랙/F" for t in texts))

    def test_free_size_soft_option_match(self) -> None:
        self.assertTrue(
            _option_soft_compatible(
                ocr_color="블랙",
                ocr_size="F",
                order_color="블랙",
                order_size=None,
                same_name_color_order_count=1,
            )
        )
        self.assertFalse(
            _option_soft_compatible(
                ocr_color="브라운",
                ocr_size="F",
                order_color="다크브라운",
                order_size=None,
                same_name_color_order_count=1,
            )
        )
        self.assertFalse(
            _option_soft_compatible(
                ocr_color="블랙",
                ocr_size="F",
                order_color="블랙",
                order_size=None,
                same_name_color_order_count=2,
            )
        )

    def test_wrapped_option_continuation_merges_to_one_product(self) -> None:
        """유돈노미-style wrap: …/그레이/세 + 미롱 + prices → one row with 세미롱."""
        page = {
            "page": 1,
            "items": [
                {"item_id": 1, "text": "3030", "bbox": [10, 100, 50, 120]},
                {
                    "item_id": 2,
                    "text": "[3030]꽈배기롱브이넥원피스/그레이/세",
                    "bbox": [60, 100, 320, 120],
                },
                {"item_id": 3, "text": "미롱", "bbox": [60, 128, 110, 148]},
                {"item_id": 4, "text": "17,000", "bbox": [200, 128, 260, 148]},
                {"item_id": 5, "text": "1", "bbox": [270, 128, 290, 148]},
                {"item_id": 6, "text": "17,000", "bbox": [300, 128, 360, 148]},
            ],
        }
        rows = generate_product_row_candidates(page)
        candidates = [row for row in rows if row["is_product_row_candidate"] is True]
        self.assertEqual(len(candidates), 1)
        combined = candidates[0]["combined_text"]
        self.assertIn("세미롱", combined)
        self.assertNotIn("미롱", combined.replace("세미롱", ""))
        self.assertIn("wrapped_option_continuation_merged", candidates[0]["review_reasons"])
        parsed = parse_product_row_candidate(candidates[0])
        self.assertEqual(parsed["fields"]["quantity"]["value"], 1)
        color = parsed["fields"]["color"]["value"] or ""
        size = parsed["fields"]["size"]["value"] or ""
        unassigned = " ".join(parsed.get("unassigned_option_tokens") or [])
        option_blob = f"{color} {size} {unassigned}"
        self.assertIn("세미롱", option_blob.replace(" ", ""))

    def test_ire_garbled_money_band_links_and_parses_qty(self) -> None:
        """이레: 가격밴드 '24,OU0 14 336, 000' 가 name_like로 떨어져 LE-2201과 안 붙던 회귀."""
        page = {
            "page": 1,
            "items": [
                {"item_id": 1, "text": "세라원피스(LE-2201)/", "bbox": [16, 588, 346, 627]},
                {"item_id": 2, "text": "24,OU0", "bbox": [266, 614, 356, 650]},
                {"item_id": 3, "text": "14", "bbox": [404, 617, 436, 650]},
                {"item_id": 4, "text": "336, 000", "bbox": [481, 618, 580, 653]},
                {"item_id": 5, "text": "배색브이넥L트(2423)∠L/B", "bbox": [17, 668, 354, 704]},
                {"item_id": 6, "text": "157010", "bbox": [269, 694, 356, 729]},
                {"item_id": 7, "text": "15,000", "bbox": [496, 696, 580, 729]},
            ],
        }
        rows = generate_product_row_candidates(page)
        candidates = [row for row in rows if row["is_product_row_candidate"] is True]
        self.assertGreaterEqual(len(candidates), 2)
        by_code = {
            (
                (parse_product_row_candidate(row)["fields"].get("product_name") or {}).get(
                    "value"
                )
                or ""
            ): parse_product_row_candidate(row)["fields"]
            for row in candidates
        }
        le2201 = next(v for k, v in by_code.items() if "2201" in k)
        self.assertEqual(le2201["quantity"]["value"], 14)
        beige = next(v for k, v in by_code.items() if "2423" in k)
        self.assertEqual(beige["quantity"]["value"], 1)
        self.assertEqual(beige["color"]["value"], "베이지")


if __name__ == "__main__":
    unittest.main()
