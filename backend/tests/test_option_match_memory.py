from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from app import option_match_memory as option_module
from app import order_excel as order_module
from app import product_field_memory as memory_module
from app.option_match_memory import (
    apply_remembered_option_to_ocr,
    option_similarity,
    suggest_order_option_candidates,
    upsert_option_rule,
)
from app.order_excel import save_order_workbook


def _order_bytes() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "발주"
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
        ]
    )
    sheet.append(["1", "A 거래처", "니트가디건", "퍼플/FREE", 2, None, None, None])
    sheet.append(["2", "A 거래처", "니트가디건", "보라/FREE", 1, None, None, None])
    sheet.append(["3", "A 거래처", "니트가디건", "블랙/FREE", 1, None, None, None])
    sheet.append(["4", "B 거래처", "니트가디건", "퍼플/FREE", 9, None, None, None])
    from io import BytesIO

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class OptionMatchMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        root = Path(self._tmpdir.name)
        self.memory = root / "product-field-memory"
        self.orders = root / "orders" / "originals"
        self.index = root / "orders" / "index"
        self.memory.mkdir(parents=True)
        self.orders.mkdir(parents=True)
        self.index.mkdir(parents=True)
        self._patches = [
            patch.object(option_module, "MemoryPath", self.memory),
            patch.object(option_module, "RulesPath", self.memory / "option-rules.json"),
            patch.object(option_module, "BackendPath", root),
            patch.object(memory_module, "MemoryPath", self.memory),
            patch.object(order_module, "BackendPath", root),
            patch.object(order_module, "OrderOriginalsPath", self.orders),
            patch.object(order_module, "OrderIndexPath", self.index),
        ]
        for item in self._patches:
            item.start()
        self.order = save_order_workbook("sample.xlsx", _order_bytes())

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()
        self._tmpdir.cleanup()

    def test_color_similarity_pastel_purple(self) -> None:
        score, reason = option_similarity("파스템퍼플", "퍼플", kind="color")
        self.assertGreaterEqual(score, 0.85)
        self.assertIn("색상", reason)

    def test_suggest_ranks_similar_colors(self) -> None:
        result = suggest_order_option_candidates(
            order_id=self.order["order_id"],
            supplier="A 거래처",
            product_name="니트가디건",
            color="파스템퍼플",
            size="FREE",
            limit=5,
        )
        candidates = result["candidates"]
        self.assertGreaterEqual(len(candidates), 2)
        top_options = [item["option"] for item in candidates[:2]]
        self.assertTrue(any("퍼플" in (opt or "") for opt in top_options))
        # B 거래처 rows must not appear
        self.assertTrue(all(item.get("supplier") == "A 거래처" for item in candidates))

    def test_rule_scoped_and_reused(self) -> None:
        saved = upsert_option_rule(
            supplier="A 거래처",
            product_name="니트가디건",
            kind="color",
            janggi_value="파스템퍼플",
            order_value="퍼플",
        )
        self.assertIn(saved["status"], {"saved", "reused"})
        conflict = upsert_option_rule(
            supplier="A 거래처",
            product_name="니트가디건",
            kind="color",
            janggi_value="파스템퍼플",
            order_value="보라",
            conflict_mode="keep",
        )
        self.assertEqual(conflict["status"], "conflict")
        color, size, notes = apply_remembered_option_to_ocr(
            supplier="A 거래처",
            product_name="니트가디건",
            color="파스템퍼플",
            size="FREE",
        )
        self.assertEqual(color, "퍼플")
        self.assertIn("applied_remembered_color_rule", notes)
        # other supplier / product not applied
        other_color, _, other_notes = apply_remembered_option_to_ocr(
            supplier="B 거래처",
            product_name="니트가디건",
            color="파스템퍼플",
            size="FREE",
        )
        self.assertEqual(other_color, "파스템퍼플")
        self.assertEqual(other_notes, [])


if __name__ == "__main__":
    unittest.main()
