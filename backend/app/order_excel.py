from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from .supplier_alias import normalize_supplier_name


BackendPath = Path(__file__).resolve().parents[1]

# 미송확인·미송최신화 예외: 발주/미송을 항상 0으로 둔다.
MISONG_FORCE_ZERO_SUPPLIER_KEYS = frozenset(
    {
        normalize_supplier_name("설화"),
        normalize_supplier_name("바이엘르협력업체"),
    }
)


def is_misong_force_zero_supplier(name: Any) -> bool:
    key = normalize_supplier_name(name)
    return bool(key) and key in MISONG_FORCE_ZERO_SUPPLIER_KEYS


def apply_misong_force_zero_qty(row: dict[str, Any]) -> dict[str, Any]:
    """설화·바이엘르협력업체 행의 발주수량·미송을 0으로 고정."""
    if is_misong_force_zero_supplier(row.get("supplier")):
        row["order_qty"] = 0
        row["missing_qty"] = 0
    return row
OrdersPath = BackendPath / "storage" / "orders"
OrderOriginalsPath = OrdersPath / "originals"
OrderIndexPath = OrdersPath / "index"
for path in (OrderOriginalsPath, OrderIndexPath):
    path.mkdir(parents=True, exist_ok=True)

ORDER_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "barcode": ("바코드번호", "바코드", "barcode"),
    "option_grade": ("옵션관리등급", "관리등급"),
    "supplier": ("공급처명", "공급처", "거래처명", "거래처"),
    "product_name": ("사입상품명", "상품명", "품명"),
    "option": ("옵션내용", "옵션", "색상/사이즈"),
    "order_qty": ("발주수량", "발주"),
    "missing_qty": ("미송", "미송수량"),
    "exchange_qty": ("교환", "교환수량"),
    # Prefer real 입고수량; 옵션메모1 is the unused Sellmate column we fill on download.
    "received_qty": ("입고수량", "입고"),
    "option_memo2": ("옵션메모2",),
    "option_memo3": ("옵션메모3", "옵션메모"),
}
# When the order sheet has no 입고수량 column, reuse unused 옵션메모1 for receive qty.
RECEIVED_QTY_FALLBACK_ALIASES: tuple[str, ...] = ("옵션메모1",)

# Display order matching the real 완료1215.xlsx header row.
ORDER_COLUMN_KEYS: tuple[str, ...] = (
    "barcode",
    "option_grade",
    "supplier",
    "product_name",
    "option",
    "order_qty",
    "missing_qty",
    "exchange_qty",
    "received_qty",
    "option_memo2",
    "option_memo3",
)

ORDER_COLUMN_LABELS: dict[str, str] = {
    "barcode": "바코드번호",
    "option_grade": "옵션관리등급",
    "supplier": "공급처명",
    "product_name": "사입상품명",
    "option": "옵션내용",
    "order_qty": "발주수량",
    "missing_qty": "미송",
    "exchange_qty": "교환",
    "received_qty": "입고수량",
    "option_memo2": "옵션메모2",
    "option_memo3": "옵션메모3",
}


class OrderExcelError(ValueError):
    """Raised when an order workbook cannot be stored or parsed."""


def save_order_workbook(filename: str, payload: bytes) -> dict[str, Any]:
    if not filename.lower().endswith((".xlsx", ".xlsm")):
        raise OrderExcelError("xlsx/xlsm 발주 엑셀만 업로드할 수 있습니다.")
    if payload[:2] != b"PK":
        raise OrderExcelError("유효한 엑셀 파일이 아닙니다.")

    order_id = str(uuid.uuid4())
    safe_name = _safe_excel_filename(filename)
    original_path = OrderOriginalsPath / f"{order_id}__{safe_name}"
    temporary_path = OrderOriginalsPath / f".{order_id}.upload.xlsx"
    try:
        temporary_path.write_bytes(payload)
        summary = read_order_workbook(temporary_path)
        temporary_path.replace(original_path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise

    record = {
        "order_id": order_id,
        "filename": safe_name,
        "original_path": str(original_path.relative_to(BackendPath)).replace("\\", "/"),
        "size_bytes": len(payload),
        "sheet_name": summary["sheet_name"],
        "header_row": summary["header_row"],
        "columns": summary["columns"],
        "row_count": summary["row_count"],
        "rows": summary["rows"],
    }
    index_path = OrderIndexPath / f"{order_id}.json"
    temporary_index = index_path.with_suffix(".json.tmp")
    temporary_index.write_text(
        json.dumps(record, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary_index.replace(index_path)
    return {
        "order_id": order_id,
        "filename": safe_name,
        "size_bytes": len(payload),
        "sheet_name": summary["sheet_name"],
        "header_row": summary["header_row"],
        "columns": summary["columns"],
        "row_count": summary["row_count"],
    }


def list_order_workbooks() -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for path in sorted(OrderIndexPath.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        records.append(
            {
                "order_id": data["order_id"],
                "filename": data["filename"],
                "size_bytes": data["size_bytes"],
                "sheet_name": data["sheet_name"],
                "header_row": data["header_row"],
                "columns": data["columns"],
                "row_count": data["row_count"],
            }
        )
    return records


def get_order_workbook(order_id: str) -> dict[str, Any]:
    path = OrderIndexPath / f"{_normalize_id(order_id)}.json"
    if not path.is_file():
        raise FileNotFoundError("발주 엑셀을 찾을 수 없습니다.")
    data = json.loads(path.read_text(encoding="utf-8"))
    # Old uploads (pre-옵션메모1 fallback) lack received_qty — repair from original header.
    if repair_received_qty_column_mapping(data):
        temporary_index = path.with_suffix(".json.tmp")
        temporary_index.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary_index.replace(path)
    # 이미 저장된 인덱스에도 예외 거래처 강제 0을 메모리에서 적용.
    for row in data.get("rows") or []:
        if isinstance(row, dict):
            apply_misong_force_zero_qty(row)
    return data


def repair_received_qty_column_mapping(data: dict[str, Any]) -> bool:
    """If index has no received_qty col, map 옵션메모1 / 입고수량 from the original sheet.

    Returns True when columns were updated (caller may persist).
    """
    columns = data.get("columns")
    if not isinstance(columns, dict):
        return False
    if columns.get("received_qty") is not None:
        return False

    header_values = _header_values_from_order_record(data)
    if not header_values:
        return False

    fallback_labels = {_normalize_header(alias) for alias in RECEIVED_QTY_FALLBACK_ALIASES}
    received_labels = {_normalize_header(alias) for alias in ORDER_FIELD_ALIASES["received_qty"]}
    chosen: int | None = None
    for column_index, cell in enumerate(header_values):
        label = _normalize_header(cell)
        if label in received_labels:
            chosen = column_index
            break
    if chosen is None:
        for column_index, cell in enumerate(header_values):
            if _normalize_header(cell) in fallback_labels:
                chosen = column_index
                break
    if chosen is None:
        return False
    columns["received_qty"] = chosen
    data["columns"] = columns
    return True


def _header_values_from_order_record(data: dict[str, Any]) -> tuple[Any, ...] | None:
    relative = data.get("original_path")
    path: Path | None = None
    if relative:
        candidate = BackendPath / str(relative)
        if candidate.is_file():
            path = candidate
    if path is None:
        order_id = data.get("order_id")
        if order_id:
            matches = list(OrderOriginalsPath.glob(f"{order_id}__*.xlsx")) + list(
                OrderOriginalsPath.glob(f"{order_id}__*.xlsm")
            )
            if matches:
                path = matches[0]
    if path is None:
        return None
    header_row = int(data.get("header_row") or 1)
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet_name = data.get("sheet_name")
        sheet = (
            workbook[sheet_name]
            if sheet_name and sheet_name in workbook.sheetnames
            else workbook[workbook.sheetnames[0]]
        )
        rows = list(sheet.iter_rows(min_row=header_row, max_row=header_row, values_only=True))
    finally:
        workbook.close()
    if not rows:
        return None
    return tuple(rows[0] or ())


def read_order_workbook(path: Path) -> dict[str, Any]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook[workbook.sheetnames[0]]
        rows = list(sheet.iter_rows(values_only=True))
    finally:
        workbook.close()

    if not rows:
        raise OrderExcelError("발주 엑셀에 시트가 비어 있습니다.")

    header_index, columns = _find_header(rows)
    mapped_rows: list[dict[str, Any]] = []
    for offset, values in enumerate(rows[header_index + 1 :], start=2):
        if values is None or all(cell is None or str(cell).strip() == "" for cell in values):
            continue
        item = {
            "excel_row": header_index + offset,
            "barcode": None,
            "option_grade": None,
            "supplier": None,
            "product_name": None,
            "option": None,
            "order_qty": None,
            "missing_qty": None,
            "exchange_qty": None,
            "received_qty": None,
            "option_memo2": None,
            "option_memo3": None,
        }
        for field, column_index in columns.items():
            if column_index >= len(values):
                continue
            raw = values[column_index]
            if field.endswith("_qty"):
                item[field] = _as_number(raw)
            else:
                item[field] = _as_text(raw)
        if not any(
            item[key] not in (None, "")
            for key in (
                "barcode",
                "supplier",
                "product_name",
                "option",
                "order_qty",
                "missing_qty",
                "exchange_qty",
                "received_qty",
            )
        ):
            continue
        apply_misong_force_zero_qty(item)
        mapped_rows.append(item)

    return {
        "sheet_name": sheet.title,
        "header_row": header_index + 1,
        "columns": columns,
        "row_count": len(mapped_rows),
        "rows": mapped_rows,
    }


def _find_header(rows: list[tuple[Any, ...]]) -> tuple[int, dict[str, int]]:
    best: tuple[int, dict[str, int]] | None = None
    fallback_labels = {_normalize_header(alias) for alias in RECEIVED_QTY_FALLBACK_ALIASES}
    for index, values in enumerate(rows[:30]):
        mapping: dict[str, int] = {}
        for column_index, cell in enumerate(values or ()):
            label = _normalize_header(cell)
            if not label:
                continue
            for field, aliases in ORDER_FIELD_ALIASES.items():
                if field in mapping:
                    continue
                if label in {_normalize_header(alias) for alias in aliases}:
                    mapping[field] = column_index
        # No dedicated 입고수량 → use unused 옵션메모1 column for receive qty.
        if "received_qty" not in mapping:
            for column_index, cell in enumerate(values or ()):
                if _normalize_header(cell) in fallback_labels:
                    mapping["received_qty"] = column_index
                    break
        required = {"barcode", "supplier", "product_name"}
        if required.issubset(mapping) and (best is None or len(mapping) > len(best[1])):
            best = (index, mapping)
    if best is None:
        raise OrderExcelError(
            "필수 열(바코드번호/공급처명/사입상품명) 헤더를 찾지 못했습니다."
        )
    return best


def _normalize_header(value: Any) -> str:
    text = _as_text(value)
    if text is None:
        return ""
    return re.sub(r"\s+", "", text).casefold()


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_number(value: Any) -> int | float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value) if float(value).is_integer() else float(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return int(number) if number.is_integer() else number


def _safe_excel_filename(filename: str) -> str:
    basename = filename.replace("\\", "/").split("/")[-1]
    basename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", basename).strip(" .")
    if not basename:
        basename = "order.xlsx"
    suffix = Path(basename).suffix.lower() or ".xlsx"
    if suffix not in {".xlsx", ".xlsm"}:
        suffix = ".xlsx"
    stem = Path(basename).stem[:150] or "order"
    return f"{stem}{suffix}"


def _normalize_id(order_id: str) -> str:
    return str(uuid.UUID(order_id))
