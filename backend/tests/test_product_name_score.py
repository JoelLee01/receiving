"""Product-name normalization: SET↔세트 and character-overlap scoring."""

from __future__ import annotations

import unittest

from app.order_match import product_name_score, _norm_product_name


class ProductNameScoreTests(unittest.TestCase):
    def test_set_equals_korean_sete(self) -> None:
        self.assertEqual(_norm_product_name("마인브이바지SET"), "마인브이바지세트")
        self.assertEqual(product_name_score("마인브이바지SET", "마인브이바지세트"), 1.0)

    def test_pants_does_not_match_skirt_set(self) -> None:
        score = product_name_score("마인브이바지SET", "마인꽈브이치마set")
        self.assertLess(score, 0.72)

    def test_char_overlap_helps_near_miss(self) -> None:
        # Same stem with short english/korean suffix difference still clears 0.75.
        self.assertGreaterEqual(product_name_score("마인브이바지SET", "마인브이바지세트"), 0.75)

    def test_bronzeberry_ocr_prefix_and_ops_o(self) -> None:
        # 장끼 드로.골덴반오픈o /먹 ↔ 발주 골덴반오픈ops / 차콜
        self.assertGreaterEqual(
            product_name_score("드로.골덴반오픈o", "골덴반오픈ops"),
            0.75,
        )
        self.assertGreaterEqual(
            product_name_score("드로.골덴반오픈0 921", "골덴반오픈ops"),
            0.75,
        )
        # raw band text keeps /먹 after style code
        self.assertGreaterEqual(
            product_name_score("드로.골덴반오픈o 921/먹", "골덴반오픈ops"),
            0.75,
        )
        # 장끼 네스.스트링나시o / 검 ↔ 발주 네스스트링나시ops / 블랙
        self.assertGreaterEqual(
            product_name_score("네스.스트링나시o", "네스스트링나시ops"),
            0.75,
        )
        self.assertGreaterEqual(
            product_name_score("네스,스트링나시0933", "네스스트링나시ops"),
            0.75,
        )
        self.assertGreaterEqual(
            product_name_score("네스.스트링나시o 933/검", "네스스트링나시ops"),
            0.75,
        )


if __name__ == "__main__":
    unittest.main()
