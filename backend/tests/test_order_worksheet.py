from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from app import order_excel as order_module
from app import order_worksheet as worksheet_module
from app.order_excel import save_order_workbook
from app.order_worksheet import (
    add_row,
    build_worksheet_view,
    cancel_row,
    collect_unregistered_ocr_products,
    compute_supplier_statuses,
    patch_cells,
    undo_last,
)


def _order_bytes() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "발주"
    sheet.append(
        [
            "바코드번호",
            "옵션관리등급",
            "공급처명",
            "사입상품명",
            "옵션내용",
            "발주수량",
            "미송",
            "교환",
            "입고수량",
            "옵션메모2",
            "옵션메모3",
        ]
    )
    sheet.append(["BC1", "일반등급", "테스트", "상품A", "블랙/M", 3, 0, 0, None, None, None])
    sheet.append(["BC2", "일반등급", "테스트", "상품B", "화이트/L", 2, 0, 0, None, None, None])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class OrderWorksheetTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        root = Path(self._tmpdir.name)
        self.orders = root / "orders" / "originals"
        self.index = root / "orders" / "index"
        self.worksheets = root / "orders" / "worksheets"
        self.orders.mkdir(parents=True)
        self.index.mkdir(parents=True)
        self.worksheets.mkdir(parents=True)
        self._patches = [
            patch.object(order_module, "BackendPath", root),
            patch.object(order_module, "OrderOriginalsPath", self.orders),
            patch.object(order_module, "OrderIndexPath", self.index),
            patch.object(order_module, "OrdersPath", root / "orders"),
            patch.object(worksheet_module, "OrdersPath", root / "orders"),
            patch.object(worksheet_module, "WorksheetPath", self.worksheets),
        ]
        for item in self._patches:
            item.start()
        self.order = save_order_workbook("desk.xlsx", _order_bytes())
        self.order_id = self.order["order_id"]

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()
        self._tmpdir.cleanup()

    def test_view_patch_add_cancel_undo(self) -> None:
        view = build_worksheet_view(self.order_id)
        self.assertEqual(view["stats"]["active"], 2)
        row_id = view["rows"][0]["row_id"]
        excel_row = view["rows"][0]["excel_row"]

        patched = patch_cells(
            self.order_id,
            patches=[{"row_id": row_id, "field": "product_name", "value": "상품A수정"}],
            expected_revision=0,
        )
        self.assertEqual(patched["revision"], 1)
        self.assertEqual(patched["rows"][0]["product_name"], "상품A수정")
        self.assertTrue(patched["rows"][0].get("desk_reviewed"))
        self.assertEqual(patched["rows"][0]["desk_status"], "검수 완료")

        added = add_row(
            self.order_id,
            values={
                "barcode": "BC-NEW",
                "supplier": "테스트",
                "product_name": "추가상품",
                "option": "네이비/F",
                "order_qty": 1,
                "option_grade": "일반등급",
            },
        )
        self.assertEqual(added["stats"]["added"], 1)
        added_id = next(r["row_id"] for r in added["rows"] if r["origin"] == "added")

        cancelled = cancel_row(self.order_id, row_id=f"excel:{excel_row}", reason="test")
        self.assertEqual(cancelled["stats"]["cancelled"], 1)

        undone = undo_last(self.order_id)
        self.assertTrue(any(r["row_id"] == f"excel:{excel_row}" and r["row_status"] == "active" for r in undone["rows"]))
        self.assertTrue(any(r["row_id"] == added_id for r in undone["rows"]))

    def test_supplier_statuses_three_way(self) -> None:
        rows = [
            {
                "supplier": "모아모아",
                "row_status": "active",
                "desk_status": "발주",
                "ocr_link_count": 0,
            },
            {
                "supplier": "이레",
                "row_status": "active",
                "desk_status": "정상 입고",
                "ocr_link_count": 1,
            },
            {
                "supplier": "거래처A",
                "row_status": "active",
                "desk_status": "발주",
                "ocr_link_count": 0,
            },
        ]
        match = {
            "matches": [
                {
                    "match_id": "m1",
                    "status": "unmatched",
                    "ocr_product": {
                        "document_id": "d1",
                        "row_id": "r1",
                        "supplier": "모아모아",
                        "product_name": "레깅스",
                        "color": "밤색",
                        "quantity": 1,
                        "filename": "모아모아.pdf",
                    },
                },
                {
                    "match_id": "m2",
                    "status": "matched",
                    "ocr_product": {
                        "document_id": "d2",
                        "row_id": "r2",
                        "supplier": "이레",
                        "product_name": "티",
                    },
                    "order_row": {"supplier": "이레", "excel_row": 2},
                },
            ],
            "pending_ocr_products": [],
        }
        pdfs = [{"id": "d1", "filename": "모아모아.pdf"}, {"id": "d2", "filename": "이레.pdf"}]
        unregistered = collect_unregistered_ocr_products(match=match, store={"excluded_ocr": []})
        self.assertEqual(len(unregistered), 1)
        self.assertEqual(unregistered[0]["supplier"], "모아모아")

        statuses = {
            item["name"]: item
            for item in compute_supplier_statuses(
                suppliers=["모아모아", "이레", "거래처A"],
                rows=rows,
                match=match,
                receiving=None,
                pdf_documents=pdfs,
                unregistered=unregistered,
            )
        }
        # 발주 미등록 OCR만 남아도 검수필요로 막지 않음(미등록 건수는 별도 표시).
        self.assertEqual(statuses["모아모아"]["status"], "ok")
        self.assertGreaterEqual(statuses["모아모아"]["unregistered_count"], 1)
        self.assertEqual(statuses["이레"]["status"], "ok")
        self.assertEqual(statuses["거래처A"]["status"], "missing_pdf")

        view = build_worksheet_view(
            self.order_id,
            match=None,
            receiving=None,
            pdf_documents=[{"id": "x", "filename": "테스트.pdf"}],
        )
        self.assertIn("supplier_statuses", view)
        self.assertIn("unregistered_ocr_products", view)

    def test_desk_review_complete_turns_ok_despite_stale_match(self) -> None:
        """검수 필요 행을 모두 처리하면 match 잔여 review 플래그와 무관하게 정상등록."""
        rows = [
            {
                "supplier": "라원",
                "row_status": "active",
                "desk_status": "검수 완료",
                "ocr_link_count": 1,
            },
            {
                "supplier": "라원",
                "row_status": "active",
                "desk_status": "발주",
                "ocr_link_count": 1,
            },
        ]
        match = {
            "matches": [
                {
                    "match_id": "stale",
                    "status": "review_required",
                    "ocr_product": {
                        "document_id": "d-rawon",
                        "row_id": "r1",
                        "supplier": "라원",
                        "product_name": "테디",
                        "filename": "라원.pdf",
                    },
                }
            ],
            "pending_ocr_products": [],
        }
        statuses = {
            item["name"]: item
            for item in compute_supplier_statuses(
                suppliers=["라원"],
                rows=rows,
                match=match,
                receiving=None,
                pdf_documents=[{"id": "d-rawon", "filename": "라원.pdf"}],
                unregistered=[],
            )
        }
        self.assertEqual(statuses["라원"]["status"], "ok")
        self.assertEqual(statuses["라원"]["label"], "정상등록")
        self.assertEqual(statuses["라원"]["review_count"], 0)

    def test_desk_fully_cleared_ok_even_with_unregistered_ocr(self) -> None:
        """미송장끼 입고수량을 수동 확정(검수 완료)하면 미등록 OCR이 남아도 정상등록."""
        rows = [
            {
                "supplier": "라원",
                "row_status": "active",
                "desk_status": "검수 완료",
                "ocr_link_count": 0,
            }
        ]
        unregistered = [
            {
                "supplier": "라원",
                "document_id": "d-rawon",
                "row_id": "ocr-1",
                "product_name": "테디점프수트",
            }
        ]
        statuses = {
            item["name"]: item
            for item in compute_supplier_statuses(
                suppliers=["라원"],
                rows=rows,
                match={"matches": [], "pending_ocr_products": []},
                receiving=None,
                pdf_documents=[{"id": "d-rawon", "filename": "라원.pdf"}],
                unregistered=unregistered,
            )
        }
        self.assertEqual(statuses["라원"]["status"], "ok")
        self.assertEqual(statuses["라원"]["label"], "정상등록")
        self.assertEqual(statuses["라원"]["review_count"], 0)
        self.assertEqual(statuses["라원"]["unregistered_count"], 1)

    def test_desk_received_qty_not_clobbered_by_receiving_zero(self) -> None:
        """작업대 입고수량 수정은 receiving 미송/0 오버레이보다 우선한다."""
        view = build_worksheet_view(self.order_id)
        row = next(r for r in view["rows"] if r.get("excel_row") == 2)
        row_id = str(row["row_id"])
        patched = patch_cells(
            self.order_id,
            patches=[{"row_id": row_id, "field": "received_qty", "value": 2}],
        )
        self.assertEqual(
            next(r for r in patched["rows"] if r["row_id"] == row_id)["received_qty"],
            2,
        )

        receiving = {
            "lines": [
                {
                    "excel_row": 2,
                    "received_qty": 0,
                    "review_required": False,
                    "include_in_receiving_csv": False,
                    "process_status": "misong_marker",
                    "reasons": ["asterisk"],
                }
            ]
        }
        enriched = build_worksheet_view(
            self.order_id,
            match=None,
            receiving=receiving,
            pdf_documents=[],
        )
        again = next(r for r in enriched["rows"] if r["row_id"] == row_id)
        self.assertEqual(again["received_qty"], 2)
        self.assertIn(again["desk_status"], {"검수 완료", "정상 입고"})

    def test_defect_exchange_lists_received_over_order_plus_missing(self) -> None:
        view = build_worksheet_view(self.order_id)
        row = next(r for r in view["rows"] if r.get("excel_row") == 2)
        patch_cells(
            self.order_id,
            patches=[{"row_id": str(row["row_id"]), "field": "received_qty", "value": 7}],
        )
        enriched = build_worksheet_view(self.order_id)
        defect = next(
            item for item in enriched["defect_exchange_rows"] if item.get("excel_row") == 2
        )
        self.assertEqual(defect["received_qty"], 7)
        self.assertEqual(defect["defect_qty"], 4)
        same = next(r for r in enriched["rows"] if r.get("excel_row") == 3)
        patch_cells(
            self.order_id,
            patches=[{"row_id": str(same["row_id"]), "field": "received_qty", "value": 2}],
        )
        again = build_worksheet_view(self.order_id)
        self.assertFalse(any(item.get("excel_row") == 3 for item in again["defect_exchange_rows"]))

    def test_order_zero_misong_only_not_sidebar_review(self) -> None:
        """발주0·미송≥1 행만 있어도 검수필요로 보지 않음. 발주≥1 빈입고는 검수."""
        from app.order_worksheet import row_needs_desk_review

        beige = {
            "supplier": "키키샵",
            "row_status": "active",
            "desk_status": "발주",
            "order_qty": 1,
            "missing_qty": 0,
            "received_qty": 0,
            "ocr_link_count": 0,
        }
        black = {
            "supplier": "키키샵",
            "row_status": "active",
            "desk_status": "발주",
            "order_qty": 0,
            "missing_qty": 1,
            "received_qty": 0,
            "ocr_link_count": 0,
        }
        self.assertTrue(row_needs_desk_review(beige, has_janggi=True))
        self.assertFalse(row_needs_desk_review(black, has_janggi=True))

        bronze_rows = [
            {
                "supplier": "브론즈베리",
                "row_status": "active",
                "desk_status": "정상 입고",
                "order_qty": 1,
                "missing_qty": 0,
                "received_qty": 1,
                "ocr_link_count": 1,
            },
            {
                "supplier": "브론즈베리",
                "row_status": "active",
                "desk_status": "발주",
                "order_qty": 0,
                "missing_qty": 0,
                "received_qty": 0,
                "ocr_link_count": 0,
            },
            {
                "supplier": "브론즈베리",
                "row_status": "active",
                "desk_status": "발주",
                "order_qty": 0,
                "missing_qty": 1,
                "received_qty": 0,
                "ocr_link_count": 0,
            },
        ]
        statuses = {
            item["name"]: item
            for item in compute_supplier_statuses(
                suppliers=["브론즈베리"],
                rows=bronze_rows,
                match={
                    "matches": [
                        {
                            "match_id": "m1",
                            "status": "matched",
                            "ocr_product": {
                                "document_id": "d-b",
                                "row_id": "r1",
                                "supplier": "브론즈베리",
                                "product_name": "골덴",
                            },
                            "order_row": {"supplier": "브론즈베리", "excel_row": 2},
                        }
                    ],
                    "pending_ocr_products": [],
                },
                receiving={
                    "lines": [
                        {
                            "supplier": "브론즈베리",
                            "review_required": True,
                            "product_name": "stale",
                        }
                    ]
                },
                pdf_documents=[{"id": "d-b", "filename": "브론즈베리.pdf"}],
                unregistered=[],
            )
        }
        self.assertEqual(statuses["브론즈베리"]["status"], "ok")
        self.assertEqual(statuses["브론즈베리"]["label"], "정상등록")
        self.assertEqual(statuses["브론즈베리"]["review_count"], 0)

    def test_unregistered_ocr_does_not_block_ok_when_desk_clear(self) -> None:
        """깜장콩처럼 검수 행이 없으면 미등록 OCR이 있어도 정상등록."""
        rows = [
            {
                "supplier": "깜장콩",
                "row_status": "active",
                "desk_status": "검수 완료",
                "order_qty": 0,
                "received_qty": 2,
                "ocr_link_count": 1,
            },
            {
                "supplier": "깜장콩",
                "row_status": "active",
                "desk_status": "발주",
                "order_qty": 0,
                "received_qty": 0,
                "ocr_link_count": 0,
            },
        ]
        statuses = {
            item["name"]: item
            for item in compute_supplier_statuses(
                suppliers=["깜장콩"],
                rows=rows,
                match={
                    "matches": [
                        {
                            "match_id": "u1",
                            "status": "unmatched",
                            "ocr_product": {
                                "document_id": "d1",
                                "row_id": "r1",
                                "supplier": "깜장콩",
                                "product_name": "FW아크네R",
                            },
                        }
                    ],
                    "pending_ocr_products": [],
                },
                receiving=None,
                pdf_documents=[{"id": "d1", "filename": "깜장콩.pdf"}],
                unregistered=[
                    {
                        "supplier": "깜장콩",
                        "document_id": "d1",
                        "row_id": "r1",
                        "product_name": "FW아크네R",
                    }
                ],
            )
        }
        self.assertEqual(statuses["깜장콩"]["status"], "ok")
        self.assertEqual(statuses["깜장콩"]["review_count"], 0)
        self.assertEqual(statuses["깜장콩"]["unregistered_count"], 1)


if __name__ == "__main__":
    unittest.main()
