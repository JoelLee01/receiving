"""Manual receive/misong qty entry when OCR cannot produce product rows."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .order_excel import get_order_workbook
from .supplier_alias import load_alias_store, suppliers_equivalent


BackendPath = Path(__file__).resolve().parents[1]
ManualPath = BackendPath / "storage" / "results" / "manual-order-qty"
ManualPath.mkdir(parents=True, exist_ok=True)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _store_path(order_id: str) -> Path:
    return ManualPath / f"{order_id}.json"


def load_manual_entries(order_id: str) -> dict[str, Any]:
    path = _store_path(order_id)
    if not path.is_file():
        return {
            "order_id": order_id,
            "updated_at": None,
            "by_document": {},
            "entries": [],
        }
    return json.loads(path.read_text(encoding="utf-8"))


def save_manual_entries(
    *,
    order_id: str,
    document_id: str,
    supplier: str | None,
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    """Upsert manual receive/misong quantities for one document's supplier rows."""
    data = load_manual_entries(order_id)
    by_doc = dict(data.get("by_document") or {})
    cleaned: list[dict[str, Any]] = []
    for item in entries:
        excel_row = item.get("excel_row")
        if excel_row is None:
            continue
        received = item.get("received_qty")
        missing = item.get("missing_qty")
        try:
            excel_row_i = int(excel_row)
        except (TypeError, ValueError):
            continue
        try:
            received_i = int(received) if received is not None and received != "" else None
        except (TypeError, ValueError):
            received_i = None
        try:
            missing_i = int(missing) if missing is not None and missing != "" else None
        except (TypeError, ValueError):
            missing_i = None
        if received_i is None and missing_i is None:
            continue
        cleaned.append(
            {
                "excel_row": excel_row_i,
                "received_qty": received_i,
                "missing_qty": missing_i,
                "barcode": item.get("barcode"),
                "product_name": item.get("product_name"),
                "option": item.get("option"),
            }
        )
    # Merge with prior entries for this document so partial (absent-option)
    # saves do not wipe earlier OCR-empty rows for the same supplier doc.
    prior_entries = list((by_doc.get(document_id) or {}).get("entries") or [])
    merged: dict[int, dict[str, Any]] = {
        int(item["excel_row"]): dict(item)
        for item in prior_entries
        if item.get("excel_row") is not None
    }
    for item in cleaned:
        merged[int(item["excel_row"])] = item
    merged_list = list(merged.values())
    by_doc[document_id] = {
        "supplier": supplier,
        "updated_at": _now(),
        "entries": merged_list,
        "done": bool(merged_list),
    }
    # Flatten for receiving merge (later documents overwrite same excel_row).
    flat: dict[int, dict[str, Any]] = {}
    for doc_id, payload in by_doc.items():
        for entry in payload.get("entries") or []:
            flat[int(entry["excel_row"])] = {
                **entry,
                "document_id": doc_id,
                "supplier": payload.get("supplier") or supplier,
            }

    data = {
        "order_id": order_id,
        "updated_at": _now(),
        "by_document": by_doc,
        "entries": list(flat.values()),
    }
    path = _store_path(order_id)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return data


def list_order_rows_for_supplier(
    *,
    order_id: str,
    supplier: str | None,
    match_run_id: str | None = None,
) -> list[dict[str, Any]]:
    order = get_order_workbook(order_id)
    alias_store = load_alias_store()
    linked_excel_rows: set[int] = set()
    if match_run_id:
        try:
            from .order_match import load_match_run

            match = load_match_run(match_run_id)
            for item in match.get("matches") or []:
                if item.get("status") != "matched":
                    continue
                row = item.get("order_row") or {}
                if row.get("excel_row") is None:
                    continue
                try:
                    linked_excel_rows.add(int(row["excel_row"]))
                except (TypeError, ValueError):
                    continue
        except (FileNotFoundError, ValueError, OSError, TypeError):
            linked_excel_rows = set()

    rows: list[dict[str, Any]] = []
    for row in order.get("rows") or []:
        if supplier and not suppliers_equivalent(supplier, row.get("supplier"), alias_store):
            continue
        excel_row = row.get("excel_row")
        try:
            excel_row_i = int(excel_row) if excel_row is not None else None
        except (TypeError, ValueError):
            excel_row_i = None
        linked = excel_row_i is not None and excel_row_i in linked_excel_rows
        rows.append(
            {
                "excel_row": excel_row,
                "barcode": row.get("barcode"),
                "supplier": row.get("supplier"),
                "product_name": row.get("product_name"),
                "option": row.get("option"),
                "order_qty": row.get("order_qty"),
                "missing_qty": row.get("missing_qty"),
                "received_qty": row.get("received_qty"),
                "linked_to_ocr": linked if match_run_id else None,
                "needs_manual": (not linked) if match_run_id else True,
            }
        )
    return rows


def document_manual_done(order_id: str, document_id: str) -> bool:
    data = load_manual_entries(order_id)
    payload = (data.get("by_document") or {}).get(document_id) or {}
    return bool(payload.get("done") and payload.get("entries"))
