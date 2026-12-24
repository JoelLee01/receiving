from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from app import complete_workbook as complete_module
from app import order_excel as order_module
from app import order_worksheet as worksheet_module
from app.complete_workbook import write_complete_workbook_from_order
from app.order_excel import save_order_workbook
from app.order_worksheet import add_row, patch_cells


def _styled_order_bytes() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "발주시트"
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
    sheet.append(["100", "테스트", "상품A", "블랙/M", 3, None, None, None])
    sheet.append(["101", "테스트", "상품B", "화이트/L", 2, None, None, None])
    sheet["A1"].font = Font(bold=True, color="FFFFFF")
    sheet["A1"].fill = PatternFill("solid", fgColor="1F4E79")
    sheet.column_dimensions["A"].width = 18.5
    sheet.row_dimensions[1].height = 22
    sheet.merge_cells("F1:G1")
    sheet.auto_filter.ref = "A1:H3"
    sheet.freeze_panes = "A2"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class CompleteWorkbookTests(unittest.TestCase):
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
            patch.object(complete_module, "BackendPath", root),
            patch.object(complete_module, "OrderOriginalsPath", self.orders),
            patch.object(worksheet_module, "OrdersPath", root / "orders"),
            patch.object(worksheet_module, "WorksheetPath", self.worksheets),
        ]
        for item in self._patches:
            item.start()
        payload = _styled_order_bytes()
        self.order = save_order_workbook("styled.xlsx", payload)
        self.source = self.orders / f"{self.order['order_id']}__styled.xlsx"
        self._source_bytes = self.source.read_bytes()

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()
        self._tmpdir.cleanup()

    def test_preserves_format_and_writes_received(self) -> None:
        destination = Path(self._tmpdir.name) / "완료엑셀.xlsx"
        detail = order_module.get_order_workbook(self.order["order_id"])
        excel_row = detail["rows"][0]["excel_row"]
        meta = write_complete_workbook_from_order(
            order_id=self.order["order_id"],
            destination=destination,
            receiving_lines=[
                {
                    "excel_row": excel_row,
                    "received_qty": 2,
                    "missing_qty": 1,
                    "exchange_qty": 0,
                }
            ],
        )
        # received 1행 + 전 행 미송 최신화로 updated_rows ≥ 1
        self.assertGreaterEqual(meta["updated_rows"], 1)
        self.assertTrue(destination.is_file())
        # original untouched
        before = getattr(self, "_source_bytes")
        self.assertEqual(self.source.read_bytes(), before)

        original = load_workbook(self.source)
        complete = load_workbook(destination)
        self.assertEqual(original.sheetnames, complete.sheetnames)
        o_sheet = original.active
        c_sheet = complete.active
        self.assertEqual(o_sheet.auto_filter.ref, c_sheet.auto_filter.ref)
        self.assertEqual(o_sheet.freeze_panes, c_sheet.freeze_panes)
        self.assertEqual(list(o_sheet.merged_cells.ranges), list(c_sheet.merged_cells.ranges))
        self.assertEqual(o_sheet.column_dimensions["A"].width, c_sheet.column_dimensions["A"].width)
        self.assertEqual(o_sheet["A1"].font.bold, c_sheet["A1"].font.bold)
        self.assertEqual(o_sheet["C2"].value, c_sheet["C2"].value)
        # received qty filled on first data row (column H = 8)
        self.assertEqual(c_sheet.cell(row=excel_row, column=8).value, 2)
        # 미송은 작업대 기존값. 파이프라인 최종미송 1로 덮지 않는다.
        self.assertIsNone(c_sheet.cell(row=excel_row, column=6).value)
        self.assertEqual(meta["received_qty_total"], 2)
        original.close()
        complete.close()

    def test_option_memo1_column_renamed_and_filled_as_입고수량(self) -> None:
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(
            [
                "바코드번호",
                "공급처명",
                "사입상품명",
                "옵션내용",
                "발주수량",
                "미송",
                "교환",
                "옵션메모1",
                "옵션메모2",
                "옵션메모3",
            ]
        )
        sheet.append(["200", "테스트", "상품C", "핑크", 5, 0, 0, None, None, None])
        buffer = io.BytesIO()
        workbook.save(buffer)
        order = save_order_workbook("memo1.xlsx", buffer.getvalue())
        detail = order_module.get_order_workbook(order["order_id"])
        excel_row = detail["rows"][0]["excel_row"]
        recv_col = int(detail["columns"]["received_qty"]) + 1
        destination = Path(self._tmpdir.name) / "완료엑셀-memo1.xlsx"
        write_complete_workbook_from_order(
            order_id=order["order_id"],
            destination=destination,
            receiving_lines=[{"excel_row": excel_row, "received_qty": 4, "missing_qty": 1}],
        )
        complete = load_workbook(destination)
        c_sheet = complete.active
        self.assertEqual(c_sheet.cell(row=1, column=recv_col).value, "입고수량")
        self.assertEqual(c_sheet.cell(row=excel_row, column=recv_col).value, 4)
        complete.close()

    def test_applies_worksheet_overlay_without_touching_original(self) -> None:
        detail = order_module.get_order_workbook(self.order["order_id"])
        excel_row = detail["rows"][0]["excel_row"]
        patch_cells(
            self.order["order_id"],
            patches=[
                {
                    "row_id": f"excel:{excel_row}",
                    "field": "product_name",
                    "value": "오버레이상품",
                }
            ],
        )
        add_row(
            self.order["order_id"],
            values={
                "barcode": "999",
                "supplier": "테스트",
                "product_name": "추가행",
                "option": "레드/S",
                "order_qty": 1,
            },
        )
        destination = Path(self._tmpdir.name) / "완료엑셀-overlay.xlsx"
        meta = write_complete_workbook_from_order(
            order_id=self.order["order_id"],
            destination=destination,
            receiving_lines=[],
        )
        self.assertEqual(meta["worksheet_overlay"]["edits_applied"], 1)
        self.assertEqual(meta["worksheet_overlay"]["added_rows_written"], 1)
        self.assertEqual(self.source.read_bytes(), self._source_bytes)
        complete = load_workbook(destination)
        sheet = complete.active
        # product_name is column C in the styled fixture
        self.assertEqual(sheet.cell(row=excel_row, column=3).value, "오버레이상품")
        self.assertEqual(sheet.cell(row=sheet.max_row, column=1).value, "999")
        self.assertEqual(sheet.cell(row=sheet.max_row, column=3).value, "추가행")
        complete.close()

    def test_desk_qty_and_blank_received_survive_export(self) -> None:
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["바코드번호", "공급처명", "사입상품명", "옵션내용", "발주수량", "미송", "교환", "입고수량"])
        sheet.append(["100", "테스트", "상품A", "블랙/M", 3, 0, 0, None])
        sheet.append(["101", "테스트", "상품B", "화이트/L", 2, 1, 0, None])
        buffer = io.BytesIO()
        workbook.save(buffer)
        order = save_order_workbook("desk-qty.xlsx", buffer.getvalue())
        detail = order_module.get_order_workbook(order["order_id"])
        excel_row = detail["rows"][0]["excel_row"]
        patch_cells(
            order["order_id"],
            patches=[
                {"row_id": f"excel:{excel_row}", "field": "missing_qty", "value": 4},
                {"row_id": f"excel:{excel_row}", "field": "exchange_qty", "value": 2},
                {"row_id": f"excel:{excel_row}", "field": "received_qty", "value": 7},
            ],
        )
        destination = Path(self._tmpdir.name) / "완료엑셀-desk.xlsx"
        meta = write_complete_workbook_from_order(
            order_id=order["order_id"],
            destination=destination,
            receiving_lines=[
                {
                    "excel_row": excel_row,
                    "received_qty": 1,
                    "missing_qty": 0,
                    "exchange_qty": -1,
                }
            ],
        )
        complete = load_workbook(destination)
        sheet = complete.active
        self.assertEqual(sheet.cell(row=excel_row, column=6).value, 4)
        self.assertEqual(sheet.cell(row=excel_row, column=7).value, 2)
        self.assertEqual(sheet.cell(row=excel_row, column=8).value, 7)
        # 두 번째 행은 작업대 입고가 비어 있으므로 완료엑셀도 빈칸. 미송은 기존 1.
        second = detail["rows"][1]["excel_row"]
        self.assertIsNone(sheet.cell(row=second, column=8).value)
        self.assertEqual(sheet.cell(row=second, column=6).value, 1)
        self.assertEqual(meta["received_qty_total"], 7)
        complete.close()


if __name__ == "__main__":
    unittest.main()
