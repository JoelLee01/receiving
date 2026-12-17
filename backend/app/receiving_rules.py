from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from .manual_order_qty import load_manual_entries
from .order_excel import get_order_workbook, is_misong_force_zero_supplier
from .order_match import load_match_run
from .receive_gate import validate_receive_line
from .supplier_alias import load_alias_store, normalize_supplier_name, resolve_canonical_supplier


BackendPath = Path(__file__).resolve().parents[1]
ReceivingPath = BackendPath / "storage" / "results" / "receiving"
ReceivingPath.mkdir(parents=True, exist_ok=True)

# 미송 업무 규칙 (셀메이트 재고 왜곡 방지):
# - ※ / ＊ / 미송 / M+ → 당일 미송. 정상 입고·입고 CSV에 넣지 않음. 미송수량으로 관리.
# - M- / 미송분 발송 → 기존 미송이 오늘 입고. 정상 입고·CSV 포함. 새 미송으로 분류하지 않음.
# - 최종 미송 = 발주수량(order_qty) + 기존미송(missing_qty 컬럼) - 정상입고.
#   발주 엑셀에서 두 컬럼은 별도 필드(완료1215 기준). 중복 합산 방지를 위해
#   기존미송을 발주수량에 다시 넣지 않으며, 기존미송만 missing_qty에서 읽는다.
# - 깜장콩: 동그라미(현행 proxy=row_type sale)만 정상 입고. 불확실하면 검수.
MISONG_ZERO_RECEIVE_MARKERS = ("※", "＊", "*", "미송")
MISONG_M_PLUS_MARKERS = ("m+",)
MISONG_M_MINUS_MARKERS = ("m-",)
# 「미송」부분 문자열보다 먼저 검사 (미송분 발송 ⊂ 미송 오탐 방지).
# bare 「미송분」 alone is too weak (버튼 전표 칸 헤더 등) — require 발송.
MISONG_ARRIVED_MARKERS = ("미송분발송", "미송분 발송")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _coalesce_shared_order_option_lines(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """When multiple OCR matches share one order excel_row, sum receive qty once.

    Keeps every OCR line for history, but only CSV-included (정상 입고) lines
    contribute. ※/M+ 미송표시 lines stay received=0 and are not summed in.
    Missing qty is recomputed from order_qty + existing_missing - summed_received.
    """
    from collections import defaultdict

    groups: dict[int, list[int]] = defaultdict(list)
    for index, line in enumerate(lines):
        if line.get("source") != "janggi":
            continue
        if line.get("excel_row") is None:
            continue
        if line.get("review_required"):
            continue
        if not line.get("include_in_receiving_csv"):
            continue
        groups[int(line["excel_row"])].append(index)

    for excel_row, indexes in groups.items():
        if len(indexes) < 2:
            continue
        primary = lines[indexes[0]]
        total_received = 0
        total_exchange = 0
        contributions: list[dict[str, Any]] = []
        for index in indexes:
            line = lines[index]
            recv = _as_int(line.get("received_qty")) or 0
            exch = _as_int(line.get("exchange_qty")) or 0
            total_received += recv
            total_exchange += exch
            contributions.append(
                {
                    "match_id": line.get("match_id"),
                    "document_id": line.get("document_id"),
                    "row_id": line.get("row_id"),
                    "received_qty": recv,
                    "exchange_qty": exch,
                }
            )
            if index == indexes[0]:
                continue
            line["include_in_receiving_csv"] = False
            line["aggregated_into_excel_row"] = excel_row
            line["received_qty_contribution"] = recv
            reasons = list(line.get("reasons") or [])
            reasons.append("qty_rolled_into_shared_order_option")
            line["reasons"] = list(dict.fromkeys(reasons))

        order_qty = _as_int(primary.get("order_qty")) or 0
        existing_missing = _as_int(primary.get("existing_missing_qty")) or 0
        primary["received_qty"] = total_received
        primary["exchange_qty"] = total_exchange
        primary["missing_qty"] = _final_missing_qty(
            order_qty, existing_missing, total_received
        )
        primary["ocr_contributions"] = contributions
        reasons = list(primary.get("reasons") or [])
        reasons.append("aggregated_multi_ocr_links")
        primary["reasons"] = list(dict.fromkeys(reasons))
    return lines


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def _final_missing_qty(
    order_qty: int,
    existing_missing_qty: int,
    received_qty: int,
) -> int:
    """최종 미송수량 = 발주수량 + 기존 미송수량 - 정상 입고수량 (음수 없음).

    order_qty / existing_missing_qty are separate order-excel columns — do not
    treat missing_qty as already folded into order_qty.
    """
    return max(int(order_qty) + int(existing_missing_qty) - int(received_qty), 0)


def _block_auto_receive_with_gate(
    *,
    line: dict[str, Any],
    ocr: dict[str, Any] | None,
    order_row: dict[str, Any] | None,
    proposed_qty: int,
) -> bool:
    """Return True if auto-receive is blocked (line already marked for review)."""
    gate = validate_receive_line(
        ocr=ocr,
        order_row=order_row,
        proposed_qty=proposed_qty,
    )
    line["receive_gate"] = {
        "ok": gate["ok"],
        "ceiling": gate["ceiling"],
        "money_implied_qty": gate["money_implied_qty"],
        "reasons": list(gate["reasons"]),
    }
    if gate["ok"]:
        line["reasons"] = list(
            dict.fromkeys([*(line.get("reasons") or []), "receive_gate_passed"])
        )
        return False
    line["received_qty"] = None
    line["janggi_misong_qty"] = 0
    line["missing_qty"] = None
    line["review_required"] = True
    line["process_status"] = "review_required"
    line["include_in_receiving_csv"] = False
    line["reasons"] = list(
        dict.fromkeys(
            [
                *(line.get("reasons") or []),
                *gate["reasons"],
                "receive_gate_blocked_auto_receive",
            ]
        )
    )
    return True


def _build_misong_confirm_suppliers(
    match_data: dict[str, Any],
    *,
    suppliers_with_janggi: set[str],
    supplier_key_fn,
) -> list[dict[str, Any]]:
    """발주수량>0 인데 장끼(OCR)가 없는 거래처 — 오전 구두거래 확인용."""
    labels: dict[str, str] = {}

    def consider(row: dict[str, Any] | None) -> None:
        if not row:
            return
        label = row.get("supplier")
        if not label:
            return
        # 설화·바이엘르협력업체는 발주/미송 강제 0 — 미송확인 목록 제외.
        if is_misong_force_zero_supplier(label):
            return
        qty = _as_int(row.get("order_qty")) or 0
        if qty <= 0:
            return
        key = supplier_key_fn(label)
        if key and key not in suppliers_with_janggi:
            labels[key] = str(label).strip()

    for item in match_data.get("matches") or []:
        consider(item.get("order_row") or {})
    for row in match_data.get("order_rows_not_in_janggi") or []:
        consider(row)

    order_id = match_data.get("order_id")
    if order_id:
        try:
            workbook = get_order_workbook(str(order_id))
            for row in workbook.get("rows") or []:
                consider(row)
        except (FileNotFoundError, ValueError, OSError):
            pass

    return [
        {
            "supplier": label,
            "item": "발주수량 있음 · 장끼 없음",
            "reason": "order_qty_without_janggi",
            "action": "발주자와 구두거래 여부 확인",
        }
        for _key, label in sorted(labels.items(), key=lambda pair: pair[1])
    ]


def _surface_text_blob(ocr_product: dict[str, Any] | None) -> str:
    """Product-line OCR only (※ on the row must win over page-level markers)."""
    if not ocr_product:
        return ""
    parts = [ocr_product.get("combined_text") or ""]
    parts.extend(str(item) for item in ocr_product.get("raw_texts") or [])
    return " ".join(parts).casefold()


def _text_blob(ocr_product: dict[str, Any] | None) -> str:
    if not ocr_product:
        return ""
    parts = [_surface_text_blob(ocr_product)]
    # Structured markers from parser / page header (라원 미송분 발송).
    for marker in ocr_product.get("misong_markers") or []:
        parts.append(str(marker))
    return " ".join(parts).casefold()


def _is_misong_legend_only(blob: str) -> bool:
    """Footnote like '※ 표시는 미송상품입니다' is not a product misong row."""
    compact = blob.replace(" ", "").casefold()
    if "미송상품" in compact or "표시는미송" in compact:
        # Legend lines are short instructional text without a real option payload.
        if "원피스" in compact or "ops" in compact or "/" in compact:
            return False
        return True
    return False


def _has_marker(blob: str, markers: tuple[str, ...]) -> bool:
    if _is_misong_legend_only(blob):
        return False
    compact = blob.replace(" ", "").casefold()
    # Prefer explicit token matches so "m-" does not collide with "m+".
    for marker in markers:
        token = marker.casefold()
        if token == "m+":
            if "m+" in compact or "ｍ+" in compact:
                return True
            continue
        if token == "m-":
            if "m+" in compact:
                continue
            if "m-" in compact or "m–" in compact or "m—" in compact:
                return True
            continue
        if token == "미송":
            # 「미송분 발송」 must not count as 당일 미송 marker.
            scrubbed = compact.replace("미송분발송", "").replace("미송분", "")
            if "미송" in scrubbed:
                return True
            continue
        if token in compact:
            return True
    return False


def _is_kamjangkong(supplier: str | None) -> bool:
    return "깜장콩" in str(supplier or "")


def _line_identity(
    *,
    match_id: str | None,
    order_row: dict[str, Any] | None,
    ocr: dict[str, Any] | None,
) -> dict[str, Any]:
    order_row = order_row or {}
    ocr = ocr or {}
    option = order_row.get("option")
    if not option:
        color = ocr.get("color") or ""
        size = ocr.get("size") or ""
        option = f"{color}/{size}".strip("/") or None
    supplier = order_row.get("supplier") or ocr.get("supplier")
    order_qty = _as_int(order_row.get("order_qty")) or 0
    existing_missing = _as_int(order_row.get("missing_qty")) or 0
    if is_misong_force_zero_supplier(supplier):
        order_qty = 0
        existing_missing = 0
    return {
        "match_id": match_id,
        "excel_row": order_row.get("excel_row"),
        "barcode": order_row.get("barcode"),
        "supplier": supplier,
        "product_name": order_row.get("product_name") or ocr.get("product_name"),
        "option": option,
        "order_qty": order_qty,
        "existing_missing_qty": existing_missing,
        "document_id": ocr.get("document_id"),
        "row_id": ocr.get("row_id"),
    }


def apply_receiving_rules(match_run_id: str) -> dict[str, Any]:
    """Receiving starts from 장끼(OCR) matches. Order-only rows are not auto-errors."""
    match_data = load_match_run(match_run_id)
    alias_store = load_alias_store()
    lines: list[dict[str, Any]] = []
    exchange_rows: list[dict[str, Any]] = []

    def _supplier_key(name: Any) -> str:
        canonical = resolve_canonical_supplier(name, alias_store) or name
        return normalize_supplier_name(canonical)

    suppliers_with_receipts: set[str] = set()
    for item in match_data.get("matches") or []:
        ocr = item.get("ocr_product")
        if ocr and ocr.get("supplier"):
            suppliers_with_receipts.add(_supplier_key(ocr.get("supplier")))
    for item in match_data.get("unmatched_ocr_products") or []:
        if item.get("supplier"):
            suppliers_with_receipts.add(_supplier_key(item.get("supplier")))
    for item in match_data.get("pending_ocr_products") or []:
        if item.get("supplier"):
            suppliers_with_receipts.add(_supplier_key(item.get("supplier")))

    # 1) Janggi-driven matches only drive receiving / exception review.
    for item in match_data.get("matches") or []:
        order_row = item.get("order_row") or {}
        ocr = item.get("ocr_product")
        status = item.get("status")
        identity = _line_identity(match_id=item.get("match_id"), order_row=order_row, ocr=ocr)
        supplier = identity["supplier"]
        product_name = identity["product_name"]
        option = identity["option"]
        order_qty = identity["order_qty"]
        existing_missing = identity["existing_missing_qty"]

        line = {
            **identity,
            "received_qty": None,
            "missing_qty": None,
            "exchange_qty": 0,
            "row_type": ocr.get("row_type") if ocr else None,
            "process_status": "pending",
            "review_required": False,
            "reasons": list(item.get("reasons") or []),
            "include_in_receiving_csv": False,
            "source": "janggi",
        }

        if ocr is None:
            line["process_status"] = "review_required"
            line["review_required"] = True
            line["reasons"].append("janggi_row_missing")
            lines.append(line)
            continue

        if status == "review_required":
            line["process_status"] = "review_required"
            line["review_required"] = True
            line["reasons"].append("janggi_order_link_review_required")
            lines.append(line)
            continue

        if status == "unmatched" or not order_row:
            # Janggi present but no order option linked → exception, not auto receive.
            line["process_status"] = "review_required"
            line["review_required"] = True
            line["reasons"].append("janggi_without_order_link")
            lines.append(line)
            continue

        if ocr.get("supplier_status") != "confirmed":
            line["process_status"] = "review_required"
            line["review_required"] = True
            line["reasons"].append("supplier_not_confirmed")
            lines.append(line)
            continue

        if ocr.get("review_required") and not ocr.get("confirmed") and not ocr.get("auto_accepted"):
            line["process_status"] = "review_required"
            line["review_required"] = True
            line["reasons"].append("ocr_row_still_requires_review")
            lines.append(line)
            continue

        qty = _as_int(ocr.get("quantity"))
        blob = _text_blob(ocr)
        row_type = ocr.get("row_type") or "unknown"
        kamjangkong = _is_kamjangkong(supplier)

        if qty is None:
            line["process_status"] = "review_required"
            line["review_required"] = True
            line["reasons"].append("received_qty_not_numeric")
            lines.append(line)
            continue

        # Exchange / return handling
        if row_type == "exchange" or row_type == "return" or qty < 0:
            exchange_qty = abs(qty)
            exchange_rows.append(
                {
                    "supplier": supplier,
                    "product_name": product_name,
                    "option": option or f"{ocr.get('color') or ''}/{ocr.get('size') or ''}".strip("/"),
                    "quantity": -abs(exchange_qty),
                }
            )
            line["exchange_qty"] = -abs(exchange_qty)

            has_normal_receive = False
            if row_type == "exchange" and not has_normal_receive:
                line["received_qty"] = abs(exchange_qty)
                line["missing_qty"] = _final_missing_qty(
                    order_qty, existing_missing, abs(exchange_qty)
                )
                if order_qty != 0:
                    line["adjusted_order_qty"] = 0
                    line["reasons"].append("exchange_only_sets_order_qty_zero")
                line["process_status"] = "exchange_special"
                line["include_in_receiving_csv"] = True
                line["reasons"].append("exchange_only_reflected_as_received")
            else:
                line["received_qty"] = 0
                line["missing_qty"] = _final_missing_qty(order_qty, existing_missing, 0)
                line["process_status"] = "exchange_or_return_separated"
                line["include_in_receiving_csv"] = False
                line["reasons"].append("exchange_or_return_not_deducted_from_receive")
            lines.append(line)
            continue

        # 미송 markers — order matters:
        # 1) 상품행 자체 ※ / M+ → 당일 미송(미입고). 페이지 헤더 미송분발송보다 우선.
        # 2) 미송분 발송 / M- → 기존 미송 오늘 입고.
        surface = _surface_text_blob(ocr)
        if _has_marker(surface, MISONG_M_PLUS_MARKERS):
            display_misong = abs(qty)
            line["received_qty"] = 0
            line["janggi_misong_qty"] = display_misong
            line["missing_qty"] = _final_missing_qty(order_qty, existing_missing, 0)
            line["process_status"] = "misong_m_plus"
            line["reasons"].append("m_plus_means_not_received_today")
            line["reasons"].append("misong_excluded_from_receiving_csv")
            line["include_in_receiving_csv"] = False
            lines.append(line)
            continue

        if _has_marker(surface, MISONG_ZERO_RECEIVE_MARKERS):
            display_misong = abs(qty)
            line["received_qty"] = 0
            line["janggi_misong_qty"] = display_misong
            line["missing_qty"] = _final_missing_qty(order_qty, existing_missing, 0)
            line["process_status"] = "misong_marker"
            line["reasons"].append("asterisk_or_misong_means_not_received_today")
            line["reasons"].append("misong_excluded_from_receiving_csv")
            if _has_marker(blob, MISONG_ARRIVED_MARKERS):
                line["reasons"].append("row_asterisk_overrides_page_misong_portion_shipped")
            line["include_in_receiving_csv"] = False
            lines.append(line)
            continue

        if _has_marker(blob, MISONG_ARRIVED_MARKERS) or _has_marker(blob, MISONG_M_MINUS_MARKERS):
            # Prior backorder shipped/arrived today → count as normal receive.
            received = abs(qty)
            arrived_via = (
                "misong_portion_shipped"
                if _has_marker(blob, MISONG_ARRIVED_MARKERS)
                else "misong_m_minus_received"
            )
            line["reasons"].append(
                "misong_portion_shipped_means_prior_misong_received_today"
                if arrived_via == "misong_portion_shipped"
                else "m_minus_means_prior_misong_received_today"
            )
            if _block_auto_receive_with_gate(
                line=line,
                ocr=ocr,
                order_row=order_row,
                proposed_qty=received,
            ):
                lines.append(line)
                continue
            line["received_qty"] = received
            line["janggi_misong_qty"] = 0
            line["missing_qty"] = _final_missing_qty(order_qty, existing_missing, received)
            line["process_status"] = arrived_via
            line["include_in_receiving_csv"] = True
            lines.append(line)
            continue

        # 깜장콩: 빨간펜 동그라미 있는 수량만 입고. 없으면 미입고(미송).
        # Circle geometry OCR 없음 → 검수에서 circled_receive True/False 명시.
        if kamjangkong:
            circled = ocr.get("circled_receive") if ocr else None
            if circled is True:
                received = abs(qty)
                line["reasons"].append("kamjangkong_red_circle_receive_only")
                if _block_auto_receive_with_gate(
                    line=line,
                    ocr=ocr,
                    order_row=order_row,
                    proposed_qty=received,
                ):
                    lines.append(line)
                    continue
                line["received_qty"] = received
                line["janggi_misong_qty"] = 0
                line["missing_qty"] = _final_missing_qty(
                    order_qty, existing_missing, received
                )
                line["process_status"] = "kamjangkong_circled_receive"
                line["include_in_receiving_csv"] = True
                lines.append(line)
                continue
            if circled is False:
                display = abs(qty) if qty is not None else 0
                line["received_qty"] = 0
                line["janggi_misong_qty"] = display
                line["missing_qty"] = _final_missing_qty(order_qty, existing_missing, 0)
                line["process_status"] = "kamjangkong_uncircled_not_received"
                line["include_in_receiving_csv"] = False
                line["reasons"].append("kamjangkong_no_red_circle_means_not_received")
                line["reasons"].append("misong_excluded_from_receiving_csv")
                lines.append(line)
                continue
            line["process_status"] = "review_required"
            line["review_required"] = True
            line["reasons"].append("kamjangkong_requires_circled_receive_flag")
            lines.append(line)
            continue

        # Normal sale receive
        if row_type in {"sale", "unknown"}:
            if row_type == "unknown":
                line["process_status"] = "review_required"
                line["review_required"] = True
                line["reasons"].append("row_type_unknown_blocks_auto_receive")
                lines.append(line)
                continue
            received = abs(qty)
            if _block_auto_receive_with_gate(
                line=line,
                ocr=ocr,
                order_row=order_row,
                proposed_qty=received,
            ):
                lines.append(line)
                continue
            line["received_qty"] = received
            line["janggi_misong_qty"] = 0
            line["missing_qty"] = _final_missing_qty(order_qty, existing_missing, received)
            line["process_status"] = "received"
            line["include_in_receiving_csv"] = True
            lines.append(line)
            continue

        line["process_status"] = "review_required"
        line["review_required"] = True
        line["reasons"].append("unhandled_row_type")
        lines.append(line)

    # 2) Order options absent from janggi — existing business rules, not auto-error.
    for order_row in match_data.get("order_rows_not_in_janggi") or []:
        supplier = order_row.get("supplier")
        product_name = order_row.get("product_name")
        option = order_row.get("option")
        order_qty = _as_int(order_row.get("order_qty")) or 0
        existing_missing = _as_int(order_row.get("missing_qty")) or 0
        line = {
            "match_id": None,
            "excel_row": order_row.get("excel_row"),
            "barcode": order_row.get("barcode"),
            "supplier": supplier,
            "product_name": product_name,
            "option": option,
            "order_qty": order_qty,
            "existing_missing_qty": existing_missing,
            "received_qty": None,
            "missing_qty": None,
            "exchange_qty": 0,
            "row_type": None,
            "process_status": "pending",
            "review_required": False,
            "reasons": ["order_option_not_in_janggi"],
            "include_in_receiving_csv": False,
            "source": "order_only",
        }
        if _supplier_key(supplier) in suppliers_with_receipts:
            # Partial receipt: product not on today's janggi → clear effect, do not auto 미송.
            line["process_status"] = "order_qty_cleared"
            line["received_qty"] = 0
            line["missing_qty"] = 0
            line["adjusted_order_qty"] = 0
            line["reasons"].append("product_absent_from_receipt_no_auto_misong")
        else:
            # Whole-supplier receipt missing is already listed once above; keep row informational.
            line["process_status"] = "awaiting_supplier_receipt"
            line["reasons"].append("awaiting_supplier_janggi_not_auto_error")
        lines.append(line)

    # 3) Manual order-qty entries (OCR-empty suppliers like 모아모아).
    order_id = str(match_data.get("order_id") or "")
    if order_id:
        manual = load_manual_entries(order_id)
        manual_by_excel = {
            int(entry["excel_row"]): entry
            for entry in (manual.get("entries") or [])
            if entry.get("excel_row") is not None
        }
        for excel_row, entry in manual_by_excel.items():
            received = _as_int(entry.get("received_qty"))
            missing_override = _as_int(entry.get("missing_qty"))
            if received is None and missing_override is None:
                continue
            existing = next(
                (line for line in lines if line.get("excel_row") == excel_row),
                None,
            )
            if existing is None:
                # Resolve order row fields from match payload / workbook.
                order_row = next(
                    (
                        row
                        for row in (match_data.get("order_rows_not_in_janggi") or [])
                        if row.get("excel_row") == excel_row
                    ),
                    None,
                )
                if order_row is None:
                    for item in match_data.get("matches") or []:
                        row = item.get("order_row") or {}
                        if row.get("excel_row") == excel_row:
                            order_row = row
                            break
                if order_row is None:
                    try:
                        workbook = get_order_workbook(order_id)
                        order_row = next(
                            (
                                row
                                for row in (workbook.get("rows") or [])
                                if row.get("excel_row") == excel_row
                            ),
                            None,
                        )
                    except (FileNotFoundError, ValueError, OSError):
                        order_row = None
                order_row = order_row or {}
                order_qty = _as_int(order_row.get("order_qty")) or 0
                existing_missing = _as_int(order_row.get("missing_qty")) or 0
                recv = received if received is not None else 0
                miss = (
                    missing_override
                    if missing_override is not None
                    else _final_missing_qty(order_qty, existing_missing, recv)
                )
                lines.append(
                    {
                        "match_id": None,
                        "excel_row": excel_row,
                        "barcode": entry.get("barcode") or order_row.get("barcode"),
                        "supplier": entry.get("supplier") or order_row.get("supplier"),
                        "product_name": entry.get("product_name")
                        or order_row.get("product_name"),
                        "option": entry.get("option") or order_row.get("option"),
                        "order_qty": order_qty,
                        "existing_missing_qty": existing_missing,
                        "received_qty": recv,
                        "missing_qty": miss,
                        "exchange_qty": 0,
                        "janggi_misong_qty": miss if recv == 0 else 0,
                        "row_type": "sale",
                        "process_status": "manual_order_qty",
                        "review_required": False,
                        "reasons": ["manual_order_qty_when_ocr_empty"],
                        "include_in_receiving_csv": bool(recv and recv > 0),
                        "source": "manual_order_qty",
                        "document_id": entry.get("document_id"),
                    }
                )
                continue

            order_qty = _as_int(existing.get("order_qty")) or 0
            existing_missing = _as_int(existing.get("existing_missing_qty")) or 0
            recv = received if received is not None else _as_int(existing.get("received_qty")) or 0
            miss = (
                missing_override
                if missing_override is not None
                else _final_missing_qty(order_qty, existing_missing, recv)
            )
            existing["received_qty"] = recv
            existing["missing_qty"] = miss
            existing["janggi_misong_qty"] = miss if recv == 0 else existing.get("janggi_misong_qty") or 0
            existing["process_status"] = "manual_order_qty"
            existing["review_required"] = False
            existing["include_in_receiving_csv"] = bool(recv and recv > 0)
            reasons = list(existing.get("reasons") or [])
            if existing.get("source") == "order_only" or "order_option_not_in_janggi" in reasons:
                reasons.append("manual_order_qty_absent_from_receipt")
            else:
                reasons.append("manual_order_qty_when_ocr_empty")
            existing["reasons"] = list(dict.fromkeys(reasons))
            existing["source"] = "manual_order_qty"
            existing["excel_row"] = existing.get("excel_row") or excel_row
            if entry.get("document_id"):
                existing["document_id"] = entry.get("document_id")

    unique_reviews = _build_misong_confirm_suppliers(
        match_data,
        suppliers_with_janggi=suppliers_with_receipts,
        supplier_key_fn=_supplier_key,
    )

    lines = _coalesce_shared_order_option_lines(lines)

    janggi_lines = [line for line in lines if line.get("source") == "janggi"]
    receivable_sources = {"janggi", "manual_order_qty"}
    auto_received = [
        line
        for line in lines
        if line.get("source") in receivable_sources
        and line.get("include_in_receiving_csv")
        and not line.get("review_required")
    ]
    exception_lines = [line for line in janggi_lines if line.get("review_required")]

    result = {
        "receiving_run_id": str(uuid.uuid4()),
        "match_run_id": match_run_id,
        "created_at": _now(),
        "lines": lines,
        "exchange_deductions": exchange_rows,
        "misong_review_suppliers": unique_reviews,
        "summary": {
            "line_count": len(lines),
            "janggi_lines": len(janggi_lines),
            "order_only_lines": sum(1 for line in lines if line.get("source") == "order_only"),
            "receivable_lines": len(auto_received),
            "auto_receive_rate": (
                round(len(auto_received) / len(janggi_lines), 4) if janggi_lines else None
            ),
            "exception_review_lines": len(exception_lines),
            "exception_review_rate": (
                round(len(exception_lines) / len(janggi_lines), 4) if janggi_lines else None
            ),
            "review_required_lines": len(exception_lines),
            "received_qty_total": sum(int(line.get("received_qty") or 0) for line in auto_received),
            "missing_qty_total": sum(
                int(line.get("missing_qty") or 0)
                for line in janggi_lines
                if line.get("missing_qty") is not None
            ),
            "exchange_count": len(exchange_rows),
            "misong_review_supplier_count": len(unique_reviews),
        },
    }
    path = ReceivingPath / f"{result['receiving_run_id']}.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return result


def load_receiving_run(receiving_run_id: str) -> dict[str, Any]:
    path = ReceivingPath / f"{receiving_run_id}.json"
    if not path.is_file():
        raise FileNotFoundError("입고 계산 결과를 찾을 수 없습니다.")
    return json.loads(path.read_text(encoding="utf-8"))
