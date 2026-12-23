from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import receiving_rules as rules


def _match_run(marker_text: str, qty: int = 2) -> dict:
    return {
        "matches": [
            {
                "match_id": "m1",
                "status": "matched",
                "ocr_product": {
                    "supplier": "테스트",
                    "supplier_status": "confirmed",
                    "product_name": "니트가디건",
                    "color": "블랙",
                    "size": "F",
                    "quantity": qty,
                    "row_type": "sale",
                    "combined_text": marker_text,
                    "raw_texts": [marker_text],
                    "confirmed": True,
                    "review_required": False,
                    "auto_accepted": True,
                },
                "order_row": {
                    "excel_row": 2,
                    "barcode": "111",
                    "supplier": "테스트",
                    "product_name": "니트가디건",
                    "option": "블랙/F",
                    "order_qty": 5,
                    "missing_qty": 0,
                },
            }
        ],
        "unmatched_ocr_products": [],
        "pending_ocr_products": [],
        "order_rows_not_in_janggi": [],
    }


class MisongMarkerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.recv = Path(self._tmpdir.name)
        self._patch = patch.object(rules, "ReceivingPath", self.recv)
        self._patch.start()
        self.recv.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmpdir.cleanup()

    def _apply(self, marker_text: str, qty: int = 2) -> dict:
        with patch.object(rules, "load_match_run", return_value=_match_run(marker_text, qty)):
            with patch.object(rules, "load_alias_store", return_value={"entries": []}):
                return rules.apply_receiving_rules("run-1")

    def test_m_plus_received_zero(self) -> None:
        line = self._apply("M+ 니트가디건/블랙/F 2")["lines"][0]
        self.assertEqual(line["received_qty"], 0)
        self.assertEqual(line["process_status"], "misong_m_plus")
        self.assertFalse(line["include_in_receiving_csv"])
        self.assertEqual(line["janggi_misong_qty"], 2)
        self.assertEqual(line["missing_qty"], 5)  # order 5 + prior 0 - recv 0

    def test_asterisk_received_zero(self) -> None:
        line = self._apply("※롱원피스/베이지/F 3", qty=3)["lines"][0]
        self.assertEqual(line["received_qty"], 0)
        self.assertEqual(line["process_status"], "misong_marker")
        self.assertFalse(line["include_in_receiving_csv"])
        self.assertEqual(line["janggi_misong_qty"], 3)

    def test_m_minus_received_qty(self) -> None:
        line = self._apply("M- 니트가디건/블랙/F 2")["lines"][0]
        self.assertEqual(line["received_qty"], 2)
        self.assertEqual(line["process_status"], "misong_m_minus_received")
        self.assertEqual(line["missing_qty"], 3)  # 5+0-2
        self.assertTrue(line["include_in_receiving_csv"])
        self.assertEqual(line["janggi_misong_qty"], 0)

    def test_misong_portion_shipped_received(self) -> None:
        # 라원 등: 「미송분 발송」= 기존 미송이 오늘 도착 → 입고 반영 (「미송」오탐 방지)
        line = self._apply("미송분 발송 테디점프수트/카키브라운 1", qty=1)["lines"][0]
        self.assertEqual(line["received_qty"], 1)
        self.assertEqual(line["process_status"], "misong_portion_shipped")
        self.assertTrue(line["include_in_receiving_csv"])
        self.assertEqual(line["janggi_misong_qty"], 0)

    def test_misong_portion_via_structured_markers_only(self) -> None:
        # 헤더에만 「미송분 발송」이 있고 상품행 combined_text 에는 없을 때.
        run = _match_run("테디점프수트/카키브라운 1", qty=1)
        ocr = run["matches"][0]["ocr_product"]
        ocr["combined_text"] = "테디점프수트/카키브라운 1"
        ocr["raw_texts"] = ["테디점프수트/카키브라운", "1"]
        ocr["misong_markers"] = ["미송분 발송"]
        run["matches"][0]["order_row"]["order_qty"] = 0
        run["matches"][0]["order_row"]["missing_qty"] = 1
        with patch.object(rules, "load_match_run", return_value=run):
            with patch.object(rules, "load_alias_store", return_value={"entries": []}):
                line = rules.apply_receiving_rules("run-1")["lines"][0]
        self.assertEqual(line["received_qty"], 1)
        self.assertEqual(line["process_status"], "misong_portion_shipped")
        self.assertTrue(line["include_in_receiving_csv"])
        self.assertEqual(line["missing_qty"], 0)  # 0+1-1

    def test_row_asterisk_overrides_page_misong_portion(self) -> None:
        # 버튼: 상품행 ※ + 페이지에 잘못 붙은 미송분발송 → 당일 미송(입고 0).
        run = _match_run("※BS-2368/BK/F 3", qty=3)
        ocr = run["matches"][0]["ocr_product"]
        ocr["combined_text"] = "※BS-2368/BK/F 23,000 3 69,000"
        ocr["raw_texts"] = ["※BS-2368/BK/F", "23,000", "3", "69,000"]
        ocr["misong_markers"] = ["※", "미송분발송"]
        with patch.object(rules, "load_match_run", return_value=run):
            with patch.object(rules, "load_alias_store", return_value={"entries": []}):
                line = rules.apply_receiving_rules("run-1")["lines"][0]
        self.assertEqual(line["received_qty"], 0)
        self.assertEqual(line["process_status"], "misong_marker")
        self.assertFalse(line["include_in_receiving_csv"])
        self.assertIn("row_asterisk_overrides_page_misong_portion_shipped", line["reasons"])

    def test_garbled_misong_header_and_missing_qty_receive_one(self) -> None:
        from app.ocr_structure import structure_ocr_page_data

        page = {
            "filename": "크레파스.pdf",
            "page": 1,
            "items": [
                {"item_id": 1, "text": "미송문", "bbox": [439, 442, 532, 483], "confidence": 0.82},
                {"item_id": 2, "text": "발", "bbox": [527, 443, 594, 482], "confidence": 0.45},
                {"item_id": 3, "text": "헤라니트/핑크/FREE", "bbox": [30, 577, 273, 608], "confidence": 0.99},
                {"item_id": 4, "text": "11,000", "bbox": [278, 600, 367, 639], "confidence": 0.92},
                {"item_id": 5, "text": "2026-12-22", "bbox": [447, 600, 592, 636], "confidence": 0.99},
                {"item_id": 6, "text": "발송소계", "bbox": [77, 656, 198, 688], "confidence": 0.99},
                {"item_id": 7, "text": "1건", "bbox": [321, 653, 369, 690], "confidence": 0.99},
                {"item_id": 8, "text": "11,000", "bbox": [507, 654, 593, 691], "confidence": 0.93},
            ],
        }
        structured = structure_ocr_page_data(
            page,
            run_id="run-crepas",
            document_id="doc-crepas",
            page_number=1,
            dpi=200,
            source="rendered",
            filename="크레파스.pdf",
            supplier_display_name="크레파스",
            supplier_status="confirmed",
        )
        products = [
            row
            for row in structured["rows"]
            if row.get("row_candidate_status") == "candidate"
        ]
        self.assertEqual(len(products), 1)
        row = products[0]
        self.assertIn("미송분 발송", row.get("misong_markers") or [])
        self.assertEqual((row.get("fields") or {}).get("quantity", {}).get("value"), 1)
        self.assertTrue(row.get("auto_confirmable"))

        run = _match_run("헤라니트/핑크/FREE", qty=1)
        ocr = run["matches"][0]["ocr_product"]
        ocr["combined_text"] = "헤라니트/핑크/FREE 11,000"
        ocr["raw_texts"] = ["헤라니트/핑크/FREE", "11,000"]
        ocr["misong_markers"] = ["미송분 발송"]
        ocr["product_name"] = "헤라니트"
        ocr["color"] = "핑크"
        ocr["size"] = "FREE"
        run["matches"][0]["order_row"]["product_name"] = "헤라니트"
        run["matches"][0]["order_row"]["option"] = "핑크"
        run["matches"][0]["order_row"]["order_qty"] = 0
        run["matches"][0]["order_row"]["missing_qty"] = 1
        with patch.object(rules, "load_match_run", return_value=run):
            with patch.object(rules, "load_alias_store", return_value={"entries": []}):
                line = rules.apply_receiving_rules("run-1")["lines"][0]
        self.assertEqual(line["received_qty"], 1)
        self.assertEqual(line["process_status"], "misong_portion_shipped")
        self.assertTrue(line["include_in_receiving_csv"])

    def test_normal_receive(self) -> None:
        line = self._apply("니트가디건/블랙/F 3", qty=3)["lines"][0]
        self.assertEqual(line["received_qty"], 3)
        self.assertTrue(line["include_in_receiving_csv"])


class RowSplitUnitTests(unittest.TestCase):
    def test_adjacent_print_lines_do_not_merge(self) -> None:
        from app.ocr_rows import structure_ocr_rows

        # Two print lines ~20px tall, centers 24px apart (> 0.62*20).
        page = {
            "page": 1,
            "run_id": "r",
            "document_id": "d",
            "items": [
                {"item_id": 1, "text": "1891/BK/F", "bbox": [10, 0, 120, 18]},
                {"item_id": 2, "text": "18,000", "bbox": [200, 0, 260, 18]},
                {"item_id": 3, "text": "1", "bbox": [270, 0, 290, 18]},
                {"item_id": 4, "text": "1729/BK/F", "bbox": [10, 24, 120, 42]},
                {"item_id": 5, "text": "19,000", "bbox": [200, 24, 260, 42]},
                {"item_id": 6, "text": "1", "bbox": [270, 24, 290, 42]},
            ],
        }
        bands = structure_ocr_rows(page)
        productish = [b for b in bands if "1891" in b["combined_text"] or "1729" in b["combined_text"]]
        self.assertGreaterEqual(len(productish), 2)
        texts = {b["combined_text"] for b in bands}
        self.assertTrue(any("1891" in t and "1729" not in t for t in texts))
        self.assertTrue(any("1729" in t and "1891" not in t for t in texts))


if __name__ == "__main__":
    unittest.main()
