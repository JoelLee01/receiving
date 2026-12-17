"""미송확인 거래처 = 발주수량>0 + 장끼 없음 only."""

from __future__ import annotations

import json
import unittest
import uuid

from app.order_match import MatchPath
from app.receiving_rules import apply_receiving_rules


def _write_match(payload: dict) -> dict:
    match_run_id = str(uuid.uuid4())
    data = {"match_run_id": match_run_id, **payload}
    path = MatchPath / f"{match_run_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


class MisongConfirmSupplierTests(unittest.TestCase):
    def test_only_order_qty_without_janggi(self) -> None:
        match = _write_match(
            {
                "order_id": None,
                "document_ids": ["doc-a"],
                "summary": {},
                "unmatched_ocr_products": [],
                "pending_ocr_products": [],
                "matches": [
                    {
                        "match_id": "with-janggi",
                        "status": "matched",
                        "reasons": [],
                        "order_row": {
                            "excel_row": 2,
                            "supplier": "아미",
                            "product_name": "티",
                            "option": "블랙",
                            "order_qty": 2,
                            "missing_qty": 0,
                            "barcode": "1",
                        },
                        "ocr_product": {
                            "document_id": "doc-a",
                            "row_id": "r1",
                            "supplier": "아미",
                            "supplier_status": "confirmed",
                            "product_name": "티",
                            "color": "블랙",
                            "size": "",
                            "quantity": 2,
                            "row_type": "sale",
                            "confirmed": True,
                            "raw_texts": [],
                            "combined_text": "티 2",
                        },
                    }
                ],
                "order_rows_not_in_janggi": [
                    {
                        "excel_row": 3,
                        "supplier": "딸래미",
                        "product_name": "원피스",
                        "option": "핑크",
                        "order_qty": 1,
                        "missing_qty": 0,
                        "barcode": "2",
                    },
                    {
                        "excel_row": 4,
                        "supplier": "럭키룸",
                        "product_name": "팬츠",
                        "option": "그레이",
                        "order_qty": 3,
                        "missing_qty": 0,
                        "barcode": "3",
                    },
                    {
                        # 발주수량 0 → 미송확인 목록에서 제외
                        "excel_row": 5,
                        "supplier": "제로발주",
                        "product_name": "스커트",
                        "option": "화이트",
                        "order_qty": 0,
                        "missing_qty": 2,
                        "barcode": "4",
                    },
                ],
            }
        )
        result = apply_receiving_rules(match["match_run_id"])
        names = [row["supplier"] for row in result["misong_review_suppliers"]]
        self.assertEqual(names, ["딸래미", "럭키룸"])
        self.assertNotIn("아미", names)
        self.assertNotIn("제로발주", names)
        self.assertTrue(
            all(
                row.get("reason") == "order_qty_without_janggi"
                for row in result["misong_review_suppliers"]
            )
        )


if __name__ == "__main__":
    unittest.main()
