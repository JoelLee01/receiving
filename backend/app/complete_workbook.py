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
    is_misong_force_zero_supplier,
)
from .order_worksheet import EDITABLE_FIELDS, load_worksheet_store, misong_zero_supplier_keys
from .supplier_alias import normalize_supplier_name


def _final_missing_qty(order_qty: int, existing_missing_qty: int, received_qty: int) -> int:
    return max(int(order_qty) + int(existing_missing_qty) - int(received_qty), 0)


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
    max_row = int(sheet.max_row or 1)
    for added in store.get("added_rows") or []:
        aid = str(added.get("row_id") or "")
        if f"added:{aid}" in cancelled:
            continue
        max_row += 1
        for field in ORDER_COLUMN_KEYS:
            col_idx = columns.get(field)
            if col_idx is None:
                continue
            sheet.cell(row=max_row, column=int(col_idx) + 1, value=added.get(field))
        added_written += 1

    return {"edits_applied": edits_applied, "added_rows_written": added_written}


def write_complete_workbook_from_order(
    *,
    order_id: str,
    destination: Path,
    receiving_lines: list[dict[str, Any]],
) -> dict[str, Any]:
    """Copy the immutable order original, then fill 입고/미송/교환 columns in place."""
    source = _original_path(order_id)
    order = get_order_workbook(order_id)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)

    # keep_vba preserves macros for .xlsm; formatting/filters survive copy+in-place edit.
    workbook = load_workbook(destination, keep_vba=source.suffix.lower() == ".xlsm")
    sheet_name = order.get("sheet_name") or workbook.sheetnames[0]
    sheet = workbook[sheet_name] if sheet_name in workbook.sheetnames else workbook.active
    columns = dict(order.get("columns") or {})
    order_col = columns.get("order_qty")
    received_col = columns.get("received_qty")
    missing_col = columns.get("missing_qty")
    exchange_col = columns.get("exchange_qty")
    header_row = int(order.get("header_row") or 1)

    # Stale index without received_qty: discover 옵션메모1/입고수량 on the copied sheet.
    if received_col is None:
        received_col = _discover_received_qty_col(sheet, header_row)
        if received_col is not None:
            columns["received_qty"] = received_col
            order["columns"] = columns

    store = load_worksheet_store(order_id)
    overlay_meta = _apply_worksheet_overlay(sheet=sheet, order=order, order_id=order_id)

    # Upload sheets often label this column 옵션메모1; download must show 입고수량.
    if received_col is not None:
        sheet.cell(row=header_row, column=int(received_col) + 1, value="입고수량")
    cancelled = (store.get("cancelled") or {})
    desk_edits = store.get("edits") or {}
    zero_keys = misong_zero_supplier_keys(store)

    # 설화·바이엘르 + 미송확인 미체크 거래처: 완료엑셀 발주(·예외는 미송도) 0.
    for raw in order.get("rows") or []:
        if raw.get("excel_row") is None:
            continue
        supplier = raw.get("supplier")
        force_zero = is_misong_force_zero_supplier(supplier)
        zero_order = force_zero or normalize_supplier_name(supplier) in zero_keys
        if not zero_order:
            continue
        excel_row = int(raw["excel_row"])
        if f"excel:{excel_row}" in cancelled:
            continue
        if order_col is not None:
            sheet.cell(row=excel_row, column=int(order_col) + 1, value=0)
        if force_zero and missing_col is not None:
            sheet.cell(row=excel_row, column=int(missing_col) + 1, value=0)

    # Same excel_row can appear more than once (multi OCR → one order option).
    # Sum received/exchange; recompute missing once (never sum per-line missing).
    by_excel_row: dict[int, dict[str, Any]] = {}
    for line in receiving_lines:
        if line.get("excel_row") is None:
            continue
        # Skip contribution-only rows already rolled into the primary CSV line.
        if line.get("aggregated_into_excel_row") is not None:
            continue
        excel_row = int(line.get("excel_row"))
        if f"excel:{excel_row}" in cancelled:
            continue
        existing = by_excel_row.get(excel_row)
        if existing is None:
            by_excel_row[excel_row] = dict(line)
            continue
        # One excel_row = one receive qty (multi-OCR must not sum 2+2+2→6).
        # Prefer CSV-primary / non-null received line; exchange may still accumulate.
        if line.get("include_in_receiving_csv") and not existing.get(
            "include_in_receiving_csv"
        ):
            by_excel_row[excel_row] = dict(line)
            existing = by_excel_row[excel_row]
        elif existing.get("received_qty") is None and line.get("received_qty") is not None:
            existing["received_qty"] = line.get("received_qty")
        left_ex = existing.get("exchange_qty")
        right_ex = line.get("exchange_qty")
        if left_ex is not None or right_ex is not None:
            try:
                existing["exchange_qty"] = (0 if left_ex is None else int(left_ex)) + (
                    0 if right_ex is None else int(right_ex)
                )
            except (TypeError, ValueError):
                existing["exchange_qty"] = right_ex if right_ex is not None else left_ex
        try:
            order_qty = int(existing.get("order_qty") or 0)
            existing_missing = int(existing.get("existing_missing_qty") or 0)
            received = int(existing.get("received_qty") or 0)
            existing["missing_qty"] = _final_missing_qty(order_qty, existing_missing, received)
        except (TypeError, ValueError):
            pass

    # 전 행 미송 최신화: desk 발주수량(미체크→0) + 기존미송 − 입고.
    order_by_excel = {
        int(row["excel_row"]): row
        for row in (order.get("rows") or [])
        if row.get("excel_row") is not None
    }
    for excel_row, base in order_by_excel.items():
        if f"excel:{excel_row}" in cancelled:
            continue
        cell_edits = desk_edits.get(str(excel_row)) or {}
        if not isinstance(cell_edits, dict):
            cell_edits = {}
        line = by_excel_row.get(excel_row) or {}
        supplier = base.get("supplier") or line.get("supplier")
        supplier_key = normalize_supplier_name(supplier)
        if is_misong_force_zero_supplier(supplier):
            order_qty = 0
            existing_missing = 0
        else:
            try:
                order_qty = int(
                    cell_edits["order_qty"]
                    if "order_qty" in cell_edits
                    else (line.get("order_qty") if line.get("order_qty") is not None else base.get("order_qty") or 0)
                )
            except (TypeError, ValueError):
                order_qty = 0
            if supplier_key in zero_keys:
                order_qty = 0
            try:
                existing_missing = int(base.get("missing_qty") or 0)
            except (TypeError, ValueError):
                existing_missing = 0
        if "received_qty" in cell_edits:
            try:
                received = int(cell_edits.get("received_qty") or 0)
            except (TypeError, ValueError):
                received = 0
        elif line.get("received_qty") is not None:
            try:
                received = int(line.get("received_qty") or 0)
            except (TypeError, ValueError):
                received = 0
        else:
            received = 0
        by_excel_row[excel_row] = {
            **line,
            "order_qty": order_qty,
            "existing_missing_qty": existing_missing,
            "received_qty": received if (line or "received_qty" in cell_edits) else line.get("received_qty"),
            "missing_qty": _final_missing_qty(order_qty, existing_missing, received),
            "exchange_qty": line.get("exchange_qty"),
            "supplier": supplier,
        }
        # received for write: prefer explicit desk/pipeline value
        if "received_qty" in cell_edits or line.get("received_qty") is not None:
            by_excel_row[excel_row]["received_qty"] = received

    updated = 0
    for excel_row, line in by_excel_row.items():
        cell_edits = desk_edits.get(str(excel_row)) or {}
        if not isinstance(cell_edits, dict):
            cell_edits = {}
        # Desk 발주수량 (장끼 없는 행 → 0) must land on 완료엑셀 even if overlay raced.
        if order_col is not None and "order_qty" in cell_edits:
            sheet.cell(row=excel_row, column=int(order_col) + 1, value=cell_edits.get("order_qty"))
            updated += 1
        if received_col is not None:
            if "received_qty" in cell_edits:
                # Desk manual receive qty wins over pipeline aggregate.
                sheet.cell(row=excel_row, column=received_col + 1, value=cell_edits.get("received_qty"))
                updated += 1
            elif line.get("received_qty") is not None:
                sheet.cell(row=excel_row, column=received_col + 1, value=line.get("received_qty"))
                updated += 1
        if missing_col is not None and line.get("missing_qty") is not None and "missing_qty" not in cell_edits:
            sheet.cell(row=excel_row, column=missing_col + 1, value=line.get("missing_qty"))
            updated += 1
        if exchange_col is not None and line.get("exchange_qty") is not None and "exchange_qty" not in cell_edits:
            sheet.cell(row=excel_row, column=exchange_col + 1, value=line.get("exchange_qty"))

    workbook.save(destination)
    workbook.close()
    return {
        "source": str(source),
        "destination": str(destination),
        "sheet_name": sheet.title,
        "updated_rows": updated,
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
