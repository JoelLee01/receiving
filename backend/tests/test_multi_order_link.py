"""Isolated tests: multiple OCR rows → one order option + qty integrity."""

from __future__ import annotations

import csv
import io
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from app.complete_workbook import write_complete_workbook_from_order
from app.order_excel import OrderOriginalsPath, save_order_workbook
from app.order_match import MatchPath, match_order_to_ocr
from app.receiving_export import ExportsPath, build_export_bundle
from app.receiving_rules import apply_receiving_rules, _final_missing_qty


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


class MultiOrderLinkTests(unittest.TestCase):
    def test_two_distinct_ocr_rows_share_one_order_option(self) -> None:
        """Type A: two janggi lines → same order option; qty sums; no OCR id dup."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            match_dir = root / "matches"
            recv_dir = root / "receiving"
            export_dir = root / "exports"
            order_dir = root / "orders"
            originals = root / "originals"
            for path in (match_dir, recv_dir, export_dir, order_dir, originals):
                path.mkdir(parents=True)

            order_bytes = _order_bytes(
                [["B-ACR", "럭키룸", "기모코모반팔T", "아이보리", 3, 0, None, None, ""]]
            )
            # save_order_workbook uses global paths — patch
            order_id = str(uuid.uuid4())
            order_payload = {
                "order_id": order_id,
                "filename": "t.xlsx",
                "rows": [
                    {
                        "excel_row": 2,
                        "barcode": "B-ACR",
                        "supplier": "럭키룸",
                        "product_name": "기모코모반팔T",
                        "option": "아이보리",
                        "order_qty": 3,
                        "missing_qty": 0,
                    }
                ],
                "columns": {
                    "received_qty": 7,
                    "missing_qty": 5,
                    "exchange_qty": 6,
                },
                "source_path": str(originals / "t.xlsx"),
            }
            (originals / "t.xlsx").write_bytes(order_bytes)

            ocr_products = [
                {
                    "document_id": "doc1",
                    "row_id": "band-011",
                    "supplier": "럭키룸",
                    "supplier_status": "confirmed",
                    "product_name": "기모코모반팔",
                    "color": "아이보리",
                    "size": None,
                    "quantity": 1,
                    "row_type": "sale",
                    "auto_confirmable": True,
                    "review_required": False,
                    "combined_text": "기모코모반팔/아이보리 1",
                },
                {
                    "document_id": "doc1",
                    "row_id": "band-012",
                    "supplier": "럭키룸",
                    "supplier_status": "confirmed",
                    "product_name": "기모코모반팔",
                    "color": "아이보리",
                    "size": None,
                    "quantity": 2,
                    "row_type": "sale",
                    "auto_confirmable": True,
                    "review_required": False,
                    "combined_text": "기모코모반팔/아이보리 2",
                },
            ]

            with (
                patch("app.order_match.MatchPath", match_dir),
                patch("app.order_match.get_order_workbook", return_value=order_payload),
                patch(
                    "app.order_match.collect_confirmed_ocr_products",
                    return_value=ocr_products,
                ),
                patch(
                    "app.order_match._auto_link_filename_aliases",
                    return_value={"linked": [], "count": 0},
                ),
                patch("app.product_code.upsert_product_code_link", return_value={"status": "ok"}),
                patch("app.product_name_links.upsert_product_name_link", return_value={"status": "ok"}),
            ):
                match = match_order_to_ocr(
                    order_id=order_id,
                    document_ids=["doc1"],
                    filename_by_id={"doc1": "a.pdf"},
                )

            statuses = [m["status"] for m in match["matches"]]
            self.assertEqual(statuses.count("matched"), 2)
            excel_rows = {
                (m.get("order_row") or {}).get("excel_row") for m in match["matches"]
            }
            self.assertEqual(excel_rows, {2})
            ocr_ids = {
                (m["ocr_product"]["document_id"], m["ocr_product"]["row_id"])
                for m in match["matches"]
            }
            self.assertEqual(len(ocr_ids), 2)

            with (
                patch("app.receiving_rules.ReceivingPath", recv_dir),
                patch("app.receiving_rules.load_match_run", return_value=match),
                patch("app.receiving_rules.get_order_workbook", return_value=order_payload),
                patch(
                    "app.receiving_rules.load_manual_entries",
                    return_value={"entries": []},
                ),
            ):
                receiving = apply_receiving_rules(match["match_run_id"])

            linked = [
                line
                for line in receiving["lines"]
                if line.get("excel_row") == 2 and line.get("include_in_receiving_csv")
            ]
            # Prefer one aggregated CSV line; accept multiple if summed correctly downstream.
            total_recv = sum(int(line.get("received_qty") or 0) for line in linked)
            self.assertEqual(total_recv, 3)
            # missing once from order 3 - received 3
            if len(linked) == 1:
                self.assertEqual(int(linked[0]["missing_qty"] or 0), 0)
            else:
                # aggregation should leave coherent missing on contributions
                self.assertEqual(_final_missing_qty(3, 0, total_recv), 0)

            # Complete-workbook keeps desk missing; received comes from the desk view.
            dest = root / "complete.xlsx"
            with (
                patch("app.complete_workbook.get_order_workbook", return_value=order_payload),
                patch(
                    "app.complete_workbook._original_path",
                    return_value=originals / "t.xlsx",
                ),
            ):
                write_complete_workbook_from_order(
                    order_id=order_id,
                    destination=dest,
                    receiving_lines=list(receiving["lines"]),
                )
            wb = load_workbook(dest)
            sheet = wb.active
            # excel_row 2 → sheet row 2; received col index 7 → column 8
            self.assertEqual(sheet.cell(2, 8).value, 3)
            self.assertEqual(sheet.cell(2, 6).value, 0)  # missing col index 5 → col 6
            wb.close()

    def test_same_ocr_row_not_duplicated_in_match_pool(self) -> None:
        """Type B guard: identical OCR identity appears at most once."""
        with tempfile.TemporaryDirectory() as tmp:
            match_dir = Path(tmp) / "matches"
            match_dir.mkdir()
            order_payload = {
                "order_id": "o1",
                "rows": [
                    {
                        "excel_row": 2,
                        "barcode": "B1",
                        "supplier": "X",
                        "product_name": "P",
                        "option": "블랙",
                        "order_qty": 2,
                    }
                ],
            }
            ocr = {
                "document_id": "d",
                "row_id": "r1",
                "supplier": "X",
                "supplier_status": "confirmed",
                "product_name": "P",
                "color": "블랙",
                "quantity": 1,
                "row_type": "sale",
                "auto_confirmable": True,
                "review_required": False,
            }
            with (
                patch("app.order_match.MatchPath", match_dir),
                patch("app.order_match.get_order_workbook", return_value=order_payload),
                patch(
                    "app.order_match.collect_confirmed_ocr_products",
                    return_value=[ocr, dict(ocr)],  # accidental dup in pool
                ),
                patch(
                    "app.order_match._auto_link_filename_aliases",
                    return_value={"linked": [], "count": 0},
                ),
                patch("app.product_code.upsert_product_code_link", return_value={"status": "ok"}),
                patch("app.product_name_links.upsert_product_name_link", return_value={"status": "ok"}),
            ):
                match = match_order_to_ocr(
                    order_id="o1", document_ids=["d"], filename_by_id={"d": "a.pdf"}
                )
            # Implementation should dedupe OCR identity before matching.
            ids = [
                (m["ocr_product"]["document_id"], m["ocr_product"]["row_id"])
                for m in match["matches"]
            ]
            self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main()
