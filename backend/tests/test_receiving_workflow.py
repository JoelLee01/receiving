from __future__ import annotations

import csv
import io
import json
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from app.order_excel import OrderOriginalsPath, save_order_workbook
from app.order_match import MatchPath, match_order_to_ocr
from app.receiving_export import ExportsPath, build_export_bundle
from app.receiving_rules import apply_receiving_rules


def _order_bytes(rows: list[list[object]]) -> bytes:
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
            "옵션메모3",
        ]
    )
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _write_match_run(payload: dict) -> dict:
    match_run_id = payload.get("match_run_id") or str(uuid.uuid4())
    payload["match_run_id"] = match_run_id
    path = MatchPath / f"{match_run_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


class ReceivingWorkflowTests(unittest.TestCase):
    def test_match_exact_and_option_conflict(self) -> None:
        order = save_order_workbook(
            "match-sample.xlsx",
            _order_bytes(
                [
                    ["111", "블랙코튼", "매니 니트", "베이지/F", 5, 0, None, None, ""],
                    ["222", "블랙코튼", "매니 니트", "블랙/F", 3, 0, None, None, ""],
                ]
            ),
        )
        ocr_products = [
            {
                "document_id": "doc-a",
                "filename": "블랙코튼.pdf",
                "row_id": "r1",
                "supplier": "블랙코튼",
                "supplier_status": "confirmed",
                "product_name": "매니 니트",
                "color": "베이지",
                "size": "F",
                "quantity": 3,
                "row_type": "sale",
                "confirmed": True,
                "raw_texts": ["매니 니트 베이지 F 3"],
                "combined_text": "매니 니트 베이지 F 3",
            },
            {
                "document_id": "doc-a",
                "filename": "블랙코튼.pdf",
                "row_id": "r2",
                "supplier": "블랙코튼",
                "supplier_status": "confirmed",
                "product_name": "매니 니트",
                "color": "네이비",
                "size": "F",
                "quantity": 3,
                "row_type": "sale",
                "confirmed": True,
                "raw_texts": ["매니 니트 네이비 F 3"],
                "combined_text": "매니 니트 네이비 F 3",
            },
        ]

        with patch("app.order_match.collect_confirmed_ocr_products", return_value=ocr_products):
            result = match_order_to_ocr(
                order_id=order["order_id"],
                document_ids=["doc-a"],
                filename_by_id={"doc-a": "블랙코튼.pdf"},
            )

        # Janggi-first: one match per OCR row.
        self.assertEqual(result.get("match_direction"), "janggi_to_order")
        self.assertEqual(len(result["matches"]), 2)
        beige = next(
            item
            for item in result["matches"]
            if (item.get("ocr_product") or {}).get("color") == "베이지"
        )
        navy = next(
            item
            for item in result["matches"]
            if (item.get("ocr_product") or {}).get("color") == "네이비"
        )
        self.assertEqual(beige["status"], "matched")
        self.assertEqual((beige.get("order_row") or {}).get("option"), "베이지/F")
        # Navy exists only on janggi; order has Black → link review / no auto match.
        self.assertIn(navy["status"], {"review_required", "unmatched"})
        not_in_janggi_options = {
            row.get("option") for row in result.get("order_rows_not_in_janggi") or []
        }
        self.assertIn("블랙/F", not_in_janggi_options)
        self.assertTrue((MatchPath / f"{result['match_run_id']}.json").is_file())
        original = OrderOriginalsPath / f"{order['order_id']}__match-sample.xlsx"
        self.assertTrue(original.is_file())

    def test_misong_formula_and_marker_exclusion(self) -> None:
        match = _write_match_run(
            {
                "order_id": "order-1",
                "document_ids": ["doc-1"],
                "summary": {},
                "unmatched_ocr_products": [],
                "pending_ocr_products": [],
                "matches": [
                    {
                        "match_id": "m1",
                        "status": "matched",
                        "reasons": [],
                        "order_row": {
                            "excel_row": 2,
                            "barcode": "1",
                            "supplier": "블랙코튼",
                            "product_name": "A",
                            "option": "베이지/F",
                            "order_qty": 5,
                            "missing_qty": 0,
                        },
                        "ocr_product": {
                            "document_id": "doc-1",
                            "row_id": "r1",
                            "supplier": "블랙코튼",
                            "supplier_status": "confirmed",
                            "product_name": "A",
                            "color": "베이지",
                            "size": "F",
                            "quantity": 3,
                            "row_type": "sale",
                            "confirmed": True,
                            "raw_texts": ["정상"],
                            "combined_text": "A 베이지 F 3",
                        },
                    },
                    {
                        "match_id": "m2",
                        "status": "matched",
                        "reasons": [],
                        "order_row": {
                            "excel_row": 3,
                            "barcode": "2",
                            "supplier": "블랙코튼",
                            "product_name": "B",
                            "option": "블랙/F",
                            "order_qty": 5,
                            "missing_qty": 0,
                        },
                        "ocr_product": {
                            "document_id": "doc-1",
                            "row_id": "r2",
                            "supplier": "블랙코튼",
                            "supplier_status": "confirmed",
                            "product_name": "B",
                            "color": "블랙",
                            "size": "F",
                            "quantity": 5,
                            "row_type": "sale",
                            "confirmed": True,
                            "raw_texts": ["※ 미송"],
                            "combined_text": "B ※ 미송 5",
                        },
                    },
                ],
            }
        )
        result = apply_receiving_rules(match["match_run_id"])
        by_id = {item["match_id"]: item for item in result["lines"]}
        self.assertEqual(by_id["m1"]["received_qty"], 3)
        self.assertEqual(by_id["m1"]["missing_qty"], 2)
        self.assertTrue(by_id["m1"]["include_in_receiving_csv"])
        self.assertEqual(by_id["m2"]["received_qty"], 0)
        self.assertEqual(by_id["m2"]["missing_qty"], 5)
        self.assertFalse(by_id["m2"]["include_in_receiving_csv"])

    def test_kamjangkong_requires_confirmed_sale(self) -> None:
        match = _write_match_run(
            {
                "order_id": "order-2",
                "document_ids": ["doc-k"],
                "summary": {},
                "unmatched_ocr_products": [],
                "pending_ocr_products": [],
                "matches": [
                    {
                        "match_id": "k1",
                        "status": "matched",
                        "reasons": [],
                        "order_row": {
                            "excel_row": 2,
                            "barcode": "9",
                            "supplier": "깜장콩",
                            "product_name": "원피스",
                            "option": "블랙/F",
                            "order_qty": 4,
                            "missing_qty": 0,
                        },
                        "ocr_product": {
                            "document_id": "doc-k",
                            "row_id": "r1",
                            "supplier": "깜장콩",
                            "supplier_status": "confirmed",
                            "product_name": "원피스",
                            "color": "블랙",
                            "size": "F",
                            "quantity": 2,
                            "row_type": "sale",
                            "confirmed": True,
                            "raw_texts": ["원피스"],
                            "combined_text": "원피스 2",
                        },
                    },
                    {
                        "match_id": "k2",
                        "status": "matched",
                        "reasons": [],
                        "order_row": {
                            "excel_row": 3,
                            "barcode": "10",
                            "supplier": "깜장콩",
                            "product_name": "블라우스",
                            "option": "화이트/F",
                            "order_qty": 3,
                            "missing_qty": 0,
                        },
                        "ocr_product": {
                            "document_id": "doc-k",
                            "row_id": "r2",
                            "supplier": "깜장콩",
                            "supplier_status": "confirmed",
                            "product_name": "블라우스",
                            "color": "화이트",
                            "size": "F",
                            "quantity": 3,
                            "row_type": "unknown",
                            "confirmed": True,
                            "raw_texts": ["블라우스"],
                            "combined_text": "블라우스 3",
                        },
                    },
                ],
            }
        )
        result = apply_receiving_rules(match["match_run_id"])
        by_id = {item["match_id"]: item for item in result["lines"]}
        # Without circled_receive flag, 깜장콩 stays in review (red-circle rule).
        self.assertTrue(by_id["k1"]["review_required"])
        self.assertFalse(by_id["k1"]["include_in_receiving_csv"])
        self.assertTrue(by_id["k2"]["review_required"])
        self.assertFalse(by_id["k2"]["include_in_receiving_csv"])

    def test_exchange_special_rule_and_separate_list(self) -> None:
        match = _write_match_run(
            {
                "order_id": "order-3",
                "document_ids": ["doc-e"],
                "summary": {},
                "unmatched_ocr_products": [],
                "pending_ocr_products": [],
                "matches": [
                    {
                        "match_id": "e1",
                        "status": "matched",
                        "reasons": [],
                        "order_row": {
                            "excel_row": 2,
                            "barcode": "7",
                            "supplier": "루리",
                            "product_name": "자켓",
                            "option": "그레이/M",
                            "order_qty": 2,
                            "missing_qty": 0,
                        },
                        "ocr_product": {
                            "document_id": "doc-e",
                            "row_id": "r1",
                            "supplier": "루리",
                            "supplier_status": "confirmed",
                            "product_name": "자켓",
                            "color": "그레이",
                            "size": "M",
                            "quantity": -1,
                            "row_type": "exchange",
                            "confirmed": True,
                            "raw_texts": ["교환"],
                            "combined_text": "교환 자켓 -1",
                        },
                    }
                ],
            }
        )
        result = apply_receiving_rules(match["match_run_id"])
        line = result["lines"][0]
        self.assertEqual(line["received_qty"], 1)
        self.assertEqual(line["adjusted_order_qty"], 0)
        self.assertTrue(line["include_in_receiving_csv"])
        self.assertEqual(len(result["exchange_deductions"]), 1)
        self.assertEqual(result["exchange_deductions"][0]["quantity"], -1)

    def test_uncertain_blocked_from_receiving_csv_and_export_files(self) -> None:
        match = _write_match_run(
            {
                "order_id": "order-4",
                "document_ids": ["doc-u"],
                "summary": {
                    "match_count": 2,
                    "matched": 1,
                    "review_required": 1,
                    "unmatched": 0,
                    "unmatched_ocr": 0,
                },
                "unmatched_ocr_products": [],
                "pending_ocr_products": [],
                "matches": [
                    {
                        "match_id": "ok",
                        "status": "matched",
                        "reasons": [],
                        "order_row": {
                            "excel_row": 2,
                            "barcode": "100",
                            "supplier": "아미",
                            "product_name": "티셔츠",
                            "option": "화이트/L",
                            "order_qty": 2,
                            "missing_qty": 0,
                        },
                        "ocr_product": {
                            "document_id": "doc-u",
                            "row_id": "r1",
                            "supplier": "아미",
                            "supplier_status": "confirmed",
                            "product_name": "티셔츠",
                            "color": "화이트",
                            "size": "L",
                            "quantity": 2,
                            "row_type": "sale",
                            "confirmed": True,
                            "raw_texts": [],
                            "combined_text": "티셔츠 2",
                        },
                    },
                    {
                        "match_id": "bad",
                        "status": "review_required",
                        "reasons": ["multiple_similar_products"],
                        "order_row": {
                            "excel_row": 3,
                            "barcode": "101",
                            "supplier": "아미",
                            "product_name": "팬츠",
                            "option": "블랙/M",
                            "order_qty": 1,
                            "missing_qty": 0,
                        },
                        "ocr_product": None,
                        "candidate_ocr_products": [],
                    },
                ],
            }
        )
        receiving = apply_receiving_rules(match["match_run_id"])
        by_id = {item["match_id"]: item for item in receiving["lines"]}
        self.assertTrue(by_id["ok"]["include_in_receiving_csv"])
        self.assertFalse(by_id["bad"]["include_in_receiving_csv"])
        self.assertTrue(by_id["bad"]["review_required"])

        export = build_export_bundle(receiving["receiving_run_id"], pdf_total=1, ocr_success=1, ocr_failed=0)
        export_dir = ExportsPath / export["export_id"]
        csv_path = export_dir / "입고엑셀.csv"
        xlsx_path = export_dir / "완료엑셀.xlsx"
        self.assertTrue(csv_path.is_file())
        self.assertTrue(xlsx_path.is_file())
        self.assertTrue((export_dir / "교환차감리스트.csv").is_file())
        self.assertFalse((export_dir / "미송확인필요거래처.csv").exists())
        self.assertTrue((export_dir / "처리결과요약.json").is_file())

        raw = csv_path.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "Cellmate rejects UTF-8 BOM")
        with csv_path.open(encoding="cp949", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(list(rows[0].keys()), ["바코드번호", "입고수량"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["바코드번호"], "100")
        self.assertEqual(rows[0]["입고수량"], "2")

        workbook = load_workbook(xlsx_path)
        sheet = workbook.active
        self.assertGreaterEqual(sheet.max_row, 3)
        workbook.close()
        self.assertFalse(export["summary"]["finalized"])


if __name__ == "__main__":
    unittest.main()
