"""Build 완료엑셀.xlsx as a format-preserving copy of the order workbook."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from .order_excel import (
    ORDER_COLUMN_KEYS,
    BackendPath,
    OrderOriginalsPath,
    get_order_workbook,
)
from .order_worksheet import EDITABLE_FIELDS, build_worksheet_view, load_worksheet_store


def _discover_received_qty_col(sheet: Any, header_row: int) -> int | None:
    """0-based column index for 입고수량 or fallback 옵션메모1 on the live sheet."""
    from .order_excel import ORDER_FIELD_ALIASES, RECEIVED_QTY_FALLBACK_ALIASES, _normalize_header

    received_labels = {_normalize_header(a) for a in ORDER_FIELD_ALIASES["received_qty"]}
    fallback_labels = {_normalize_header(a) for a in RECEIVED_QTY_FALLBACK_ALIASES}
    max_col = int(sheet.max_column or 0)
    fallback_idx: int | None = None
    for col in range(1, max_col + 1):
        label = _normalize_header(sheet.cell(row=header_row, column=col).value)
        if label in received_labels:
            return col - 1
        if fallback_idx is None and label in fallback_labels:
            fallback_idx = col - 1
    return fallback_idx


def _original_path(order_id: str) -> Path:
    order = get_order_workbook(order_id)
    relative = order.get("original_path")
    if relative:
        path = BackendPath / relative
        if path.is_file():
            return path
    matches = list(OrderOriginalsPath.glob(f"{order_id}__*.xlsx")) + list(
        OrderOriginalsPath.glob(f"{order_id}__*.xlsm")
    )
    if not matches:
        raise FileNotFoundError("발주 원본 엑셀 파일을 찾을 수 없습니다.")
    return matches[0]


def _apply_worksheet_overlay(
    *,
    sheet: Any,
    order: dict[str, Any],
    order_id: str,
) -> dict[str, int]:
    """Apply desk cell edits + append active added rows. Never touches the original file."""
    store = load_worksheet_store(order_id)
    columns = order.get("columns") or {}
    cancelled = store.get("cancelled") or {}
    edits_applied = 0
    for excel_key, cell_edits in (store.get("edits") or {}).items():
        try:
            excel_row = int(excel_key)
        except (TypeError, ValueError):
            continue
        if f"excel:{excel_row}" in cancelled:
            continue
        if not isinstance(cell_edits, dict):
            continue
        for field, value in cell_edits.items():
            if field not in EDITABLE_FIELDS:
                continue
            col_idx = columns.get(field)
            if col_idx is None:
                continue
            sheet.cell(row=excel_row, column=int(col_idx) + 1, value=value)
            edits_applied += 1

    added_written = 0
    added_sheet_rows: dict[str, int] = {}
    max_row = int(sheet.max_row or 1)
    for added in store.get("added_rows") or []:
        aid = str(added.get("row_id") or "")
        if f"added:{aid}" in cancelled:
            continue
        max_row += 1
        added_sheet_rows[f"added:{aid}"] = max_row
        for field in ORDER_COLUMN_KEYS:
            col_idx = columns.get(field)
            if col_idx is None:
                continue
            sheet.cell(row=max_row, column=int(col_idx) + 1, value=added.get(field))
        added_written += 1

    return {
        "edits_applied": edits_applied,
        "added_rows_written": added_written,
        "added_sheet_rows": added_sheet_rows,
    }


def _cell_value(value: Any) -> Any:
    """작업대 표시값 그대로. 빈칸은 빈칸으로 둔다."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return int(value) if float(value).is_integer() else value
    text = str(value).strip()
    try:
        number = float(text)
    except ValueError:
        return value
    return int(number) if number.is_integer() else number


def _qty_int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


DESK_QTY_FIELDS = ("order_qty", "missing_qty", "exchange_qty", "received_qty")


def _fallback_desk_rows(
    order: dict[str, Any],
    order_id: str,
    receiving_lines: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Index 없이 넘어온 테스트 payload용. 작업대와 같이 desk 수정이 파이프라인보다 우선."""
    store = load_worksheet_store(order_id)
    edits: dict[str, dict[str, Any]] = store.get("edits") or {}
    cancelled = store.get("cancelled") or {}
    rows: list[dict[str, Any]] = []
    for raw in order.get("rows") or []:
        excel_row = raw.get("excel_row")
        key = f"excel:{excel_row}"
        row = {field: raw.get(field) for field in ORDER_COLUMN_KEYS}
        row["excel_row"] = excel_row
        row["row_id"] = key
        row["origin"] = "original"
        row["row_status"] = "cancelled" if key in cancelled else "active"
        patch = edits.get(str(excel_row)) or edits.get(key) or {}
        row.update({k: v for k, v in patch.items() if k in EDITABLE_FIELDS})
        rows.append(row)
    for added in store.get("added_rows") or []:
        aid = str(added.get("row_id") or "")
        key = f"added:{aid}"
        row = {field: added.get(field) for field in ORDER_COLUMN_KEYS}
        row["excel_row"] = added.get("excel_row")
        row["row_id"] = key
        row["origin"] = "added"
        row["row_status"] = "cancelled" if key in cancelled else "active"
        rows.append(row)

    recv_by_excel: dict[int, dict[str, Any]] = {}
    for line in receiving_lines or []:
        excel_row = line.get("excel_row")
        if excel_row is None:
            continue
        key = int(excel_row)
        existing = recv_by_excel.get(key)
        if existing is None or line.get("include_in_receiving_csv"):
            recv_by_excel[key] = line
    for row in rows:
        if row.get("origin") != "original" or row.get("excel_row") is None:
            continue
        excel_row = int(row["excel_row"])
        patch = edits.get(str(excel_row)) or {}
        if "received_qty" in patch:
            row["received_qty"] = patch.get("received_qty")
            continue
        line = recv_by_excel.get(excel_row)
        if line and line.get("received_qty") is not None:
            row["received_qty"] = line.get("received_qty")
    return rows


def _desk_rows_for_export(
    order_id: str,
    order: dict[str, Any],
    receiving_lines: list[dict[str, Any]],
    match: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    try:
        view = build_worksheet_view(
            order_id,
            match=match,
            receiving={"lines": list(receiving_lines or [])},
        )
        return list(view.get("rows") or [])
    except FileNotFoundError:
        return _fallback_desk_rows(order, order_id, receiving_lines)


def write_complete_workbook_from_order(
    *,
    order_id: str,
    destination: Path,
    receiving_lines: list[dict[str, Any]],
    match: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Copy the immutable order original, then write the quantities the desk shows.

    발주·미송·교환·입고는 작업대(build_worksheet_view)와 같은 값이다. 미송은 기존
    미송 그대로 두고, 최종미송(발주+기존미송−입고)은 misong CSV에서만 계산한다.
    """
    source = _original_path(order_id)
    order = get_order_workbook(order_id)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)

    # keep_vba preserves macros for .xlsm; formatting/filters survive copy+in-place edit.
    workbook = load_workbook(destination, keep_vba=source.suffix.lower() == ".xlsm")
    sheet_name = order.get("sheet_name") or workbook.sheetnames[0]
    sheet = workbook[sheet_name] if sheet_name in workbook.sheetnames else workbook.active
    columns = dict(order.get("columns") or {})
    header_row = int(order.get("header_row") or 1)

    # Stale index without received_qty: discover 옵션메모1/입고수량 on the copied sheet.
    if columns.get("received_qty") is None:
        discovered = _discover_received_qty_col(sheet, header_row)
        if discovered is not None:
            columns["received_qty"] = discovered

    overlay_meta = _apply_worksheet_overlay(sheet=sheet, order=order, order_id=order_id)

    # Upload sheets often label this column 옵션메모1; download must show 입고수량.
    received_col = columns.get("received_qty")
    if received_col is not None:
        sheet.cell(row=header_row, column=int(received_col) + 1, value="입고수량")

    desk_rows = _desk_rows_for_export(
        order_id,
        order,
        list(receiving_lines or []),
        match,
    )
    added_sheet_row = dict(overlay_meta.get("added_sheet_rows") or {})

    updated = 0
    received_total = 0
    for row in desk_rows:
        if row.get("row_status") != "active":
            continue
        received_total += _qty_int(row.get("received_qty"))
        row_id = str(row.get("row_id") or "")
        if row.get("origin") == "added":
            sheet_row = added_sheet_row.get(row_id)
        elif row.get("excel_row") is not None:
            sheet_row = int(row["excel_row"])
        else:
            sheet_row = None
        if sheet_row is None:
            continue
        for field in DESK_QTY_FIELDS:
            col_idx = columns.get(field)
            if col_idx is None:
                continue
            sheet.cell(row=sheet_row, column=int(col_idx) + 1, value=_cell_value(row.get(field)))
            updated += 1

    workbook.save(destination)
    workbook.close()
    return {
        "source": str(source),
        "destination": str(destination),
        "sheet_name": sheet.title,
        "updated_rows": updated,
        "received_qty_total": received_total,
        "worksheet_overlay": overlay_meta,
        "preserved": [
            "sheet_structure",
            "cell_styles",
            "column_widths",
            "merged_cells",
            "auto_filter",
            "freeze_panes",
            "original_bytes_untouched",
        ],
    }
