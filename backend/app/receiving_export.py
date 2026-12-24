from __future__ import annotations

import csv
import json
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from openpyxl import Workbook

from .complete_workbook import write_complete_workbook_from_order
from .order_excel import get_order_workbook, is_misong_force_zero_supplier
from .order_match import load_match_run
from .order_worksheet import (
    load_worksheet_store,
    misong_zero_supplier_keys,
    restore_misong_wiped_order_qty,
    save_misong_confirm_selection,
)
from .receiving_rules import load_receiving_run
from .supplier_alias import normalize_supplier_name


def _final_missing_qty(order_qty: int, existing_missing_qty: int, received_qty: int) -> int:
    return max(int(order_qty) + int(existing_missing_qty) - int(received_qty), 0)


BackendPath = Path(__file__).resolve().parents[1]
ExportsPath = BackendPath / "storage" / "results" / "exports"
ExportsPath.mkdir(parents=True, exist_ok=True)
KST = ZoneInfo("Asia/Seoul")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def export_date_stamp(when: datetime | None = None) -> str:
    """MMDD in Asia/Seoul — e.g. 1217."""
    return (when or datetime.now(KST)).strftime("%m%d")


def export_download_filename(kind: str, *, when: datetime | None = None) -> str:
    """Browser download name: 입고엑셀1217.csv / 완료엑셀1217.xlsx / misong1217.csv."""
    stamp = export_date_stamp(when)
    mapping = {
        "receiving_csv": f"입고엑셀{stamp}.csv",
        "complete_xlsx": f"완료엑셀{stamp}.xlsx",
        "exchange_csv": f"교환차감리스트{stamp}.csv",
        "summary_json": f"처리결과요약{stamp}.json",
        "misong_csv": f"misong{stamp}.csv",
    }
    return mapping.get(kind) or f"export-{stamp}"


def _resolve_receiving_run_id_for_order(
    order_id: str, explicit: str | None = None
) -> str | None:
    """Use explicit id, else newest pipeline receiving run for this order."""
    if explicit and str(explicit).strip():
        return str(explicit).strip()
    try:
        from .processing_history import PipelinePath

        ranked: list[tuple[tuple[str, float], str]] = []
        for path in PipelinePath.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            if str(data.get("order_id") or "") != str(order_id):
                continue
            rid = data.get("receiving_run_id")
            if not rid:
                continue
            created = str(data.get("created_at") or "")
            mtime = path.stat().st_mtime
            ranked.append(((created, mtime), str(rid)))
        if not ranked:
            # Fall back to latest pipeline only when it belongs to this order.
            from .processing_history import get_latest_pipeline

            latest = get_latest_pipeline()
            if latest and str(latest.get("order_id") or "") == str(order_id):
                rid = latest.get("receiving_run_id")
                return str(rid) if rid else None
            return None
        ranked.sort(key=lambda item: item[0], reverse=True)
        return ranked[0][1]
    except (OSError, ValueError, TypeError):
        return None


def _received_qty_by_excel_row(
    receiving_run_id: str | None,
    desk_edits: dict[str, Any],
) -> dict[int, int]:
    """엑셀 행별 입고수량. desk 수정 > 파이프라인 정상입고."""
    result: dict[int, int] = {}
    if receiving_run_id:
        try:
            receiving = load_receiving_run(receiving_run_id)
            for line in receiving.get("lines") or []:
                if line.get("excel_row") is None:
                    continue
                if line.get("aggregated_into_excel_row") is not None:
                    continue
                excel_row = int(line["excel_row"])
                existing = result.get(excel_row)
                qty = line.get("received_qty")
                include = bool(line.get("include_in_receiving_csv"))
                try:
                    qty_int = int(qty) if qty is not None else None
                except (TypeError, ValueError):
                    qty_int = None
                if include and qty_int is not None:
                    result[excel_row] = qty_int
                elif existing is None and qty_int is not None:
                    result[excel_row] = qty_int
                elif existing is None and include:
                    result[excel_row] = 0
        except (FileNotFoundError, OSError, ValueError, TypeError):
            pass

    for key, cell in (desk_edits or {}).items():
        if not isinstance(cell, dict) or "received_qty" not in cell:
            continue
        try:
            excel_row = int(key)
            result[excel_row] = int(cell.get("received_qty") or 0)
        except (TypeError, ValueError):
            continue
    return result


def build_misong_csv_bundle(
    order_id: str,
    *,
    keep_suppliers: list[str] | None = None,
    zero_suppliers: list[str] | None = None,
    receiving_run_id: str | None = None,
) -> dict[str, Any]:
    """미체크 거래처 발주수량 0 반영 후 최종미송≥1 행만 CP949 CSV로 저장.

    수식: 최종미송 = max(발주 + 기존미송 − 입고, 0) — 전 행.
    """
    # 예전에 desk 발주수량을 0으로 덮어쓴 편집이 있으면 먼저 원복.
    restore_meta = restore_misong_wiped_order_qty(order_id)
    selection = save_misong_confirm_selection(
        order_id,
        keep_suppliers=keep_suppliers,
        zero_suppliers=zero_suppliers,
    )
    keep_keys = set(selection.get("keep_suppliers") or [])
    zero_keys = set(selection.get("zero_suppliers") or []) | misong_zero_supplier_keys(
        load_worksheet_store(order_id)
    )

    order = get_order_workbook(order_id)
    store = load_worksheet_store(order_id)
    desk_edits: dict[str, Any] = store.get("edits") or {}
    cancelled: dict[str, Any] = store.get("cancelled") or {}

    resolved_receiving_run_id = _resolve_receiving_run_id_for_order(
        order_id, receiving_run_id
    )
    recv_by_excel = _received_qty_by_excel_row(resolved_receiving_run_id, desk_edits)

    export_id = str(uuid.uuid4())
    export_dir = ExportsPath / export_id
    export_dir.mkdir(parents=True, exist_ok=True)
    misong_csv = export_dir / "misong.csv"

    rows_out: list[dict[str, Any]] = []

    def _as_int(value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    def consider_row(
        *,
        excel_row: int | None,
        barcode: Any,
        supplier: Any,
        base_order_qty: Any,
        base_missing: Any,
        row_id_key: str,
        added_values: dict[str, Any] | None = None,
    ) -> None:
        if row_id_key in cancelled:
            return
        supplier_key = normalize_supplier_name(supplier)
        force_zero = is_misong_force_zero_supplier(supplier) or supplier_key in zero_keys
        # 기존미송 = 발주 원본 미송 열 (예외 거래처만 0).
        existing_missing = 0 if is_misong_force_zero_supplier(supplier) else _as_int(base_missing)
        # 발주수량: desk 실데이터 유지. 미체크/예외만 계산 시 0.
        order_qty = _as_int(base_order_qty)
        if excel_row is not None:
            cell = desk_edits.get(str(excel_row)) or {}
            if isinstance(cell, dict) and "order_qty" in cell:
                order_qty = _as_int(cell.get("order_qty"))
        if added_values is not None and "order_qty" in added_values:
            order_qty = _as_int(added_values.get("order_qty"))
        if force_zero:
            order_qty = 0
        if is_misong_force_zero_supplier(supplier):
            existing_missing = 0

        received = 0
        if excel_row is not None and int(excel_row) in recv_by_excel:
            received = _as_int(recv_by_excel.get(int(excel_row)))
        if added_values is not None and "received_qty" in added_values:
            received = _as_int(added_values.get("received_qty"))

        final_missing = _final_missing_qty(order_qty, existing_missing, received)
        code = str(barcode or "").strip()
        if final_missing >= 1 and code:
            rows_out.append({"바코드번호": code, "미송수량": final_missing})

    for raw in order.get("rows") or []:
        excel_row = raw.get("excel_row")
        if excel_row is None:
            continue
        consider_row(
            excel_row=int(excel_row),
            barcode=raw.get("barcode"),
            supplier=raw.get("supplier"),
            base_order_qty=raw.get("order_qty"),
            base_missing=raw.get("missing_qty"),
            row_id_key=f"excel:{int(excel_row)}",
        )

    for added in store.get("added_rows") or []:
        aid = str(added.get("row_id") or "")
        consider_row(
            excel_row=None,
            barcode=added.get("barcode"),
            supplier=added.get("supplier"),
            base_order_qty=added.get("order_qty"),
            base_missing=added.get("missing_qty"),
            row_id_key=f"added:{aid}",
            added_values=added,
        )

    with misong_csv.open("w", encoding="cp949", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["바코드번호", "미송수량"],
            delimiter=",",
            lineterminator="\r\n",
        )
        writer.writeheader()
        writer.writerows(rows_out)

    created_at = _now()
    meta = {
        "export_id": export_id,
        "created_at": created_at,
        "order_id": order_id,
        "receiving_run_id": resolved_receiving_run_id,
        "kind": "misong_csv",
        "restored": restore_meta,
        "selection": selection,
        "keep_suppliers": sorted(keep_keys),
        "zero_suppliers": sorted(zero_keys),
        "row_count": len(rows_out),
        "received_rows": len(recv_by_excel),
        "paths": {
            "dir": str(export_dir),
            "misong_csv": str(misong_csv.relative_to(BackendPath)),
        },
    }
    (export_dir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return meta


def build_export_bundle(
    receiving_run_id: str,
    *,
    pdf_total: int | None = None,
    ocr_success: int | None = None,
    ocr_failed: int | None = None,
) -> dict[str, Any]:
    receiving = load_receiving_run(receiving_run_id)
    match_data = load_match_run(receiving["match_run_id"])
    export_id = str(uuid.uuid4())
    export_dir = ExportsPath / export_id
    export_dir.mkdir(parents=True, exist_ok=True)

    receiving_csv = export_dir / "입고엑셀.csv"
    complete_xlsx = export_dir / "완료엑셀.xlsx"
    exchange_csv = export_dir / "교환차감리스트.csv"
    summary_json = export_dir / "처리결과요약.json"

    # Desk worksheet edits (입고수량 등) overlay receiving lines for CSV + 완료엑셀.
    order_id = match_data.get("order_id")
    desk_edits: dict[str, Any] = {}
    if order_id:
        try:
            desk_edits = (load_worksheet_store(str(order_id)).get("edits") or {})
        except (FileNotFoundError, OSError, ValueError, TypeError):
            desk_edits = {}

    # A. Receiving CSV — Cellmate upload format:
    # 바코드번호 + 입고수량 only. Excel 「CSV (쉼표로 분리)」= CP949 + comma
    # (utf-8-sig is rejected by Cellmate upload).
    with receiving_csv.open("w", encoding="cp949", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["바코드번호", "입고수량"],
            delimiter=",",
            lineterminator="\r\n",
        )
        writer.writeheader()
        # 1) Collapse to one qty per excel_row (matches 완료엑셀).
        #    Multi-OCR links to the same option must not multiply desk edits
        #    (깜장콩 버터 핑크: desk 2 × 3 OCR lines → false CSV 6).
        # 2) Then aggregate by barcode for Cellmate upload.
        by_excel_row: dict[int, dict[str, Any]] = {}
        for line in receiving.get("lines") or []:
            if line.get("excel_row") is None:
                continue
            if line.get("aggregated_into_excel_row") is not None:
                continue
            excel_row = int(line.get("excel_row"))
            existing = by_excel_row.get(excel_row)
            if existing is None:
                by_excel_row[excel_row] = dict(line)
                continue
            # Prefer a CSV-primary / non-review line when merging duplicates.
            if line.get("include_in_receiving_csv") and not existing.get(
                "include_in_receiving_csv"
            ):
                by_excel_row[excel_row] = dict(line)
                continue
            if existing.get("received_qty") is None and line.get("received_qty") is not None:
                by_excel_row[excel_row] = dict(line)

        barcode_qty: dict[str, int] = {}
        for excel_row, line in by_excel_row.items():
            cell_edits = desk_edits.get(str(excel_row))
            desk_recv = None
            if isinstance(cell_edits, dict) and "received_qty" in cell_edits:
                try:
                    desk_recv = int(cell_edits.get("received_qty"))
                except (TypeError, ValueError):
                    desk_recv = None
            include = bool(line.get("include_in_receiving_csv")) or (
                desk_recv is not None and desk_recv > 0
            )
            if not include:
                continue
            if line.get("review_required") and desk_recv is None:
                continue
            barcode = line.get("barcode")
            if barcode is None or str(barcode).strip() == "":
                continue
            key = str(barcode).strip()
            try:
                # Desk qty is per excel_row (once). Never multiply by OCR link count.
                qty = desk_recv if desk_recv is not None else int(line.get("received_qty") or 0)
            except (TypeError, ValueError):
                continue
            if qty <= 0:
                continue
            barcode_qty[key] = barcode_qty.get(key, 0) + qty
        for barcode, qty in barcode_qty.items():
            writer.writerow({"바코드번호": barcode, "입고수량": qty})

    # B. Complete XLSX — copy order original (keep filters/styles), fill qty columns.
    complete_meta: dict[str, Any] = {"mode": "legacy_sheet"}
    try:
        if order_id:
            complete_meta = write_complete_workbook_from_order(
                order_id=str(order_id),
                destination=complete_xlsx,
                receiving_lines=list(receiving.get("lines") or []),
                match=match_data,
            )
            complete_meta["mode"] = "order_copy"
        else:
            raise FileNotFoundError("order_id missing")
    except Exception:
        # Fallback: previous flat sheet (never mutate the order original).
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "완료결과"
        headers = [
            "거래처명",
            "상품명",
            "옵션",
            "색상",
            "사이즈",
            "발주수량",
            "조정발주수량",
            "기존미송수량",
            "입고수량",
            "미송수량",
            "교환수량",
            "처리상태",
            "검수필요",
            "입고CSV포함",
            "사유",
            "바코드",
            "매칭상태",
        ]
        sheet.append(headers)
        match_by_id = {item.get("match_id"): item for item in match_data.get("matches") or []}
        for line in receiving.get("lines") or []:
            match = match_by_id.get(line.get("match_id")) or {}
            ocr = match.get("ocr_product") or {}
            sheet.append(
                [
                    line.get("supplier") or "",
                    line.get("product_name") or "",
                    line.get("option") or "",
                    ocr.get("color") or "",
                    ocr.get("size") or "",
                    line.get("order_qty"),
                    line.get("adjusted_order_qty") if "adjusted_order_qty" in line else "",
                    line.get("existing_missing_qty"),
                    line.get("received_qty") if line.get("received_qty") is not None else "",
                    line.get("missing_qty") if line.get("missing_qty") is not None else "",
                    line.get("exchange_qty") or 0,
                    line.get("process_status") or "",
                    "Y" if line.get("review_required") else "N",
                    "Y" if line.get("include_in_receiving_csv") else "N",
                    ";".join(line.get("reasons") or []),
                    line.get("barcode") or "",
                    match.get("status") or "",
                ]
            )
        workbook.save(complete_xlsx)
        complete_meta = {"mode": "legacy_sheet_fallback"}

    # C. Exchange deduction list
    with exchange_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["거래처명", "상품명", "옵션", "수량"])
        writer.writeheader()
        for row in receiving.get("exchange_deductions") or []:
            writer.writerow(
                {
                    "거래처명": row.get("supplier") or "",
                    "상품명": row.get("product_name") or "",
                    "옵션": row.get("option") or "",
                    "수량": row.get("quantity"),
                }
            )

    match_summary = match_data.get("summary") or {}
    receiving_summary = receiving.get("summary") or {}
    summary = {
        "export_id": export_id,
        "created_at": _now(),
        "receiving_run_id": receiving_run_id,
        "match_run_id": receiving.get("match_run_id"),
        "pdf_total": pdf_total,
        "ocr_success": ocr_success,
        "ocr_failed": ocr_failed,
        # Janggi-centric KPIs
        "janggi_product_rows": match_summary.get("janggi_product_rows")
        or match_summary.get("ocr_product_rows"),
        "janggi_extract_rate": match_summary.get("janggi_extract_rate"),
        "janggi_qty_extract_rate": match_summary.get("janggi_qty_extract_rate"),
        "janggi_order_link_rate": match_summary.get("janggi_order_link_rate"),
        "janggi_linked_to_order": match_summary.get("janggi_linked_to_order")
        or match_summary.get("matched"),
        "auto_receive_rate": receiving_summary.get("auto_receive_rate"),
        "exception_review_rate": receiving_summary.get("exception_review_rate"),
        "exception_review_lines": receiving_summary.get("exception_review_lines")
        or receiving_summary.get("review_required_lines"),
        "order_rows_not_in_janggi": match_summary.get("order_rows_not_in_janggi")
        or match_summary.get("unmatched_order"),
        "received_qty_total": receiving_summary.get("received_qty_total"),
        "missing_qty_total": receiving_summary.get("missing_qty_total"),
        "exchange_count": receiving_summary.get("exchange_count"),
        "misong_review_supplier_count": receiving_summary.get("misong_review_supplier_count"),
        # Compatibility
        "product_row_count": match_summary.get("janggi_usable_rows")
        or match_summary.get("match_count"),
        "auto_matched": match_summary.get("matched"),
        "user_review_required": match_summary.get("review_required"),
        "unmatched_orders": match_summary.get("order_rows_not_in_janggi")
        or match_summary.get("unmatched_order"),
        "unmatched_ocr": match_summary.get("janggi_unlinked") or match_summary.get("unmatched_ocr"),
        "finalized": receiving_summary.get("review_required_lines", 0) == 0,
        "files": {
            "receiving_csv": str(receiving_csv.relative_to(BackendPath)),
            "complete_xlsx": str(complete_xlsx.relative_to(BackendPath)),
            "exchange_csv": str(exchange_csv.relative_to(BackendPath)),
            "summary_json": str(summary_json.relative_to(BackendPath)),
        },
        "misong_confirm_suppliers": [
            str(row.get("supplier") or "").strip()
            for row in (receiving.get("misong_review_suppliers") or [])
            if str(row.get("supplier") or "").strip()
        ],
        # 완료엑셀 입고수량 열의 합 (작업대 표시값 기준).
        "desk_received_qty_total": complete_meta.get("received_qty_total"),
    }
    summary_json.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    meta = {
        "export_id": export_id,
        "created_at": summary["created_at"],
        "receiving_run_id": receiving_run_id,
        "summary": summary,
        "complete_workbook": complete_meta,
        "paths": {
            "dir": str(export_dir),
            **summary["files"],
        },
    }
    (export_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def resolve_export_file(export_id: str, kind: str) -> Path:
    export_dir = ExportsPath / export_id
    if not export_dir.is_dir():
        raise FileNotFoundError("내보내기 결과를 찾을 수 없습니다.")
    mapping = {
        "receiving_csv": export_dir / "입고엑셀.csv",
        "complete_xlsx": export_dir / "완료엑셀.xlsx",
        "exchange_csv": export_dir / "교환차감리스트.csv",
        "summary_json": export_dir / "처리결과요약.json",
        "misong_csv": export_dir / "misong.csv",
    }
    path = mapping.get(kind)
    if path is None or not path.is_file():
        raise FileNotFoundError("요청한 결과 파일이 없습니다.")
    return path


def resolve_export_download_name(export_id: str, kind: str) -> str:
    """Prefer export created_at (KST MMDD); fall back to today."""
    when: datetime | None = None
    meta_path = ExportsPath / export_id / "meta.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            created = str(meta.get("created_at") or "")
            if created:
                # created_at is stored as UTC ...Z
                when = datetime.fromisoformat(created.replace("Z", "+00:00")).astimezone(KST)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            when = None
    return export_download_filename(kind, when=when)
