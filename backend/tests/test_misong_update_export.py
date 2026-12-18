"""설화/바이엘르 강제0 · 미체크 발주0 · misong CSV(최종미송≥1, CP949)."""

from __future__ import annotations

import csv
import io
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from app import complete_workbook as complete_module
from app import order_excel as order_module
from app import order_worksheet as worksheet_module
from app import receiving_export as export_mod
from app.order_excel import (
    apply_misong_force_zero_qty,
    get_order_workbook,
    is_misong_force_zero_supplier,
    save_order_workbook,
)
from app.order_match import MatchPath
from app.order_worksheet import load_worksheet_store, patch_cells, save_misong_confirm_selection
from app.receiving_export import build_misong_csv_bundle, export_download_filename
from app.receiving_rules import apply_receiving_rules
from app.complete_workbook import write_complete_workbook_from_order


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
    # 설화 — 강제 0 대상
    sheet.append(["S1", "일반등급", "설화", "원피스", "블랙", 5, 2, 0, None, None, None])
    # 바이엘르 협력업체 (공백 포함) — 강제 0 대상
    sheet.append(
        ["B1", "일반등급", "바이엘르 협력업체", "자켓", "그레이", 4, 1, 0, None, None, None]
    )
    # 구두확인 후보 — 미체크 시 발주 0
    sheet.append(["A1", "일반등급", "아미", "티", "화이트", 3, 2, 0, None, None, None])
    # 구두확인 후보 — 체크 유지
    sheet.append(["L1", "일반등급", "럭키룸", "팬츠", "핑크", 2, 0, 0, None, None, None])
    # 기존미송만 있어 최종미송≥1
    sheet.append(["Z1", "일반등급", "제로발주", "스커트", "블루", 0, 3, 0, None, None, None])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _write_match(payload: dict) -> dict:
    match_run_id = str(uuid.uuid4())
    data = {"match_run_id": match_run_id, **payload}
    path = MatchPath / f"{match_run_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


class MisongForceZeroTests(unittest.TestCase):
    def test_name_variants(self) -> None:
        self.assertTrue(is_misong_force_zero_supplier("설화"))
        self.assertTrue(is_misong_force_zero_supplier("바이엘르협력업체"))
        self.assertTrue(is_misong_force_zero_supplier("바이엘르 협력업체"))
        self.assertFalse(is_misong_force_zero_supplier("아미"))

    def test_apply_row(self) -> None:
        row = {"supplier": "설화", "order_qty": 9, "missing_qty": 4}
        apply_misong_force_zero_qty(row)
        self.assertEqual(row["order_qty"], 0)
        self.assertEqual(row["missing_qty"], 0)


class MisongConfirmExcludesForceZeroTests(unittest.TestCase):
    def test_excluded_from_misong_review(self) -> None:
        match = _write_match(
            {
                "order_id": None,
                "document_ids": [],
                "summary": {},
                "unmatched_ocr_products": [],
                "pending_ocr_products": [],
                "matches": [],
                "order_rows_not_in_janggi": [
                    {
                        "excel_row": 2,
                        "supplier": "설화",
                        "product_name": "원피스",
                        "option": "블랙",
                        "order_qty": 5,
                        "missing_qty": 2,
                        "barcode": "S1",
                    },
                    {
                        "excel_row": 3,
                        "supplier": "바이엘르협력업체",
                        "product_name": "자켓",
                        "option": "그레이",
                        "order_qty": 4,
                        "missing_qty": 1,
                        "barcode": "B1",
                    },
                    {
                        "excel_row": 4,
                        "supplier": "아미",
                        "product_name": "티",
                        "option": "화이트",
                        "order_qty": 3,
                        "missing_qty": 0,
                        "barcode": "A1",
                    },
                ],
            }
        )
        result = apply_receiving_rules(match["match_run_id"])
        names = [row["supplier"] for row in result["misong_review_suppliers"]]
        self.assertEqual(names, ["아미"])
        self.assertNotIn("설화", names)
        self.assertNotIn("바이엘르협력업체", names)


class MisongCsvExportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        root = Path(self._tmpdir.name)
        self.orders = root / "orders" / "originals"
        self.index = root / "orders" / "index"
        self.worksheets = root / "orders" / "worksheets"
        self.exports = root / "exports"
        for path in (self.orders, self.index, self.worksheets, self.exports):
            path.mkdir(parents=True)
        self._patches = [
            patch.object(order_module, "BackendPath", root),
            patch.object(order_module, "OrderOriginalsPath", self.orders),
            patch.object(order_module, "OrderIndexPath", self.index),
            patch.object(order_module, "OrdersPath", root / "orders"),
            patch.object(worksheet_module, "OrdersPath", root / "orders"),
            patch.object(worksheet_module, "WorksheetPath", self.worksheets),
            patch.object(export_mod, "BackendPath", root),
            patch.object(export_mod, "ExportsPath", self.exports),
            patch.object(complete_module, "BackendPath", root),
            patch.object(complete_module, "OrderOriginalsPath", self.orders),
        ]
        for item in self._patches:
            item.start()
        self.order = save_order_workbook("misong.xlsx", _order_bytes())
        self.order_id = self.order["order_id"]

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()
        self._tmpdir.cleanup()

    def test_upload_forces_zero_on_exceptions(self) -> None:
        detail = get_order_workbook(self.order_id)
        by_supplier = {str(r["supplier"]): r for r in detail["rows"]}
        self.assertEqual(by_supplier["설화"]["order_qty"], 0)
        self.assertEqual(by_supplier["설화"]["missing_qty"], 0)
        self.assertEqual(by_supplier["바이엘르 협력업체"]["order_qty"], 0)
        self.assertEqual(by_supplier["바이엘르 협력업체"]["missing_qty"], 0)
        self.assertEqual(by_supplier["아미"]["order_qty"], 3)

    def test_filename_stamp(self) -> None:
        name = export_download_filename("misong_csv")
        self.assertTrue(name.startswith("misong"))
        self.assertTrue(name.endswith(".csv"))
        self.assertEqual(len(name), len("misongMMDD.csv"))

    def test_zero_unchecked_and_csv_filter(self) -> None:
        # 아미 미체크 → 발주0, 럭키룸 체크 유지. 입고 없음.
        meta = build_misong_csv_bundle(
            self.order_id,
            keep_suppliers=["럭키룸"],
            zero_suppliers=["아미", "럭키룸"],
            receiving_run_id=None,
        )
        self.assertIn("아미", meta.get("zero_suppliers") or [])
        path = self.exports / meta["export_id"] / "misong.csv"
        self.assertTrue(path.is_file())
        text = path.read_text(encoding="cp949")
        reader = csv.DictReader(io.StringIO(text))
        rows = list(reader)
        by_code = {r["바코드번호"]: int(r["미송수량"]) for r in rows}
        # 아미: 발주0 + 기존미송2 − 0 = 2
        self.assertEqual(by_code.get("A1"), 2)
        # 럭키룸: 발주2 + 0 − 0 = 2 (체크 유지)
        self.assertEqual(by_code.get("L1"), 2)
        # 제로발주: 0+3=3
        self.assertEqual(by_code.get("Z1"), 3)
        # 설화/바이엘르는 강제 0 → CSV 미포함
        self.assertNotIn("S1", by_code)
        self.assertNotIn("B1", by_code)
        # 헤더
        self.assertEqual(reader.fieldnames, ["바코드번호", "미송수량"])

    def test_selection_does_not_wipe_desk_order_qty(self) -> None:
        detail = get_order_workbook(self.order_id)
        ami = next(r for r in detail["rows"] if r["supplier"] == "아미")
        before = ami.get("order_qty")
        save_misong_confirm_selection(
            self.order_id, keep_suppliers=[], zero_suppliers=["아미"]
        )
        meta = build_misong_csv_bundle(
            self.order_id,
            keep_suppliers=[],
            zero_suppliers=["아미"],
            receiving_run_id=None,
        )
        store = load_worksheet_store(self.order_id)
        cell = store.get("edits", {}).get(str(ami["excel_row"])) or {}
        self.assertNotIn("order_qty", cell)
        # 계산에서는 미체크 → 발주0 취급 (기존미송2만 남음)
        path = self.exports / meta["export_id"] / "misong.csv"
        with path.open(encoding="cp949") as handle:
            rows = list(csv.DictReader(handle))
        by_code = {r["바코드번호"]: int(r["미송수량"]) for r in rows}
        self.assertEqual(by_code.get("A1"), 2)
        self.assertEqual(before, 3)

    def test_formula_subtracts_received(self) -> None:
        """최종미송 = 발주 + 기존미송 − 입고."""
        from app.order_worksheet import _save_store

        detail = get_order_workbook(self.order_id)
        ami = next(r for r in detail["rows"] if r["supplier"] == "아미")
        # 발주3 + 미송2 − 입고4 = 1
        store = load_worksheet_store(self.order_id)
        edits = dict(store.get("edits") or {})
        edits[str(ami["excel_row"])] = {"received_qty": 4}
        store["edits"] = edits
        _save_store(store)

        meta = build_misong_csv_bundle(
            self.order_id,
            keep_suppliers=["아미"],
            zero_suppliers=[],
            receiving_run_id=None,
        )
        path = self.exports / meta["export_id"] / "misong.csv"
        with path.open(encoding="cp949") as handle:
            rows = list(csv.DictReader(handle))
        by_code = {r["바코드번호"]: int(r["미송수량"]) for r in rows}
        self.assertEqual(by_code.get("A1"), 1)
        # desk 발주수량은 유지
        cell = load_worksheet_store(self.order_id).get("edits", {}).get(str(ami["excel_row"])) or {}
        self.assertNotEqual(cell.get("order_qty"), 0)

    def test_manual_order_qty_zero_survives_misong_and_complete(self) -> None:
        """장끼 없는 행: 사용자가 발주수량 0 → 미송 CSV 제외 + 완료엑셀 발주 0."""
        from openpyxl import load_workbook

        detail = get_order_workbook(self.order_id)
        # 럭키룸: 발주2 · 기존미송0 — 장끼 미포함이면 발주만 0으로 지우면 됨
        lucky = next(r for r in detail["rows"] if r["supplier"] == "럭키룸")
        lucky_row = int(lucky["excel_row"])
        patch_cells(
            self.order_id,
            patches=[{"row_id": f"excel:{lucky_row}", "field": "order_qty", "value": 0}],
        )
        self.assertEqual(
            (load_worksheet_store(self.order_id).get("edits") or {})
            .get(str(lucky_row), {})
            .get("order_qty"),
            0,
        )

        meta = build_misong_csv_bundle(
            self.order_id,
            keep_suppliers=["럭키룸"],
            zero_suppliers=[],
            receiving_run_id=None,
        )
        # Must not be wiped by restore_misong_wiped_order_qty
        self.assertEqual(
            (load_worksheet_store(self.order_id).get("edits") or {})
            .get(str(lucky_row), {})
            .get("order_qty"),
            0,
        )
        path = self.exports / meta["export_id"] / "misong.csv"
        with path.open(encoding="cp949") as handle:
            rows = list(csv.DictReader(handle))
        by_code = {r["바코드번호"]: int(r["미송수량"]) for r in rows}
        self.assertNotIn("L1", by_code)

        dest = self.exports / "complete-zero-order.xlsx"
        write_complete_workbook_from_order(
            order_id=self.order_id,
            destination=dest,
            receiving_lines=[],
        )
        wb = load_workbook(dest)
        sheet = wb.active
        order_col = int(detail["columns"]["order_qty"]) + 1
        self.assertEqual(sheet.cell(row=lucky_row, column=order_col).value, 0)
        wb.close()


if __name__ == "__main__":
    unittest.main()
