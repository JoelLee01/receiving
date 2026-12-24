"""Editable order worksheet overlay — never mutates original Excel bytes.

Layers:
  1) Immutable original rows from order index JSON
  2) Cell edits / added / cancelled rows in worksheets/{order_id}.json
  3) Optional receiving/match status enrichment for the desk UI
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Literal

from .order_excel import (
    ORDER_COLUMN_KEYS,
    ORDER_COLUMN_LABELS,
    OrdersPath,
    get_order_workbook,
    is_misong_force_zero_supplier,
)


WorksheetPath = OrdersPath / "worksheets"
WorksheetPath.mkdir(parents=True, exist_ok=True)

EDITABLE_FIELDS = frozenset(
    {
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
    }
)
# Desk may override computed receive qty; keep empty for forward-compat merges.
READ_ONLY_FIELDS = frozenset()

RowOrigin = Literal["original", "added"]
RowStatus = Literal["active", "cancelled", "replaced"]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _worksheet_path(order_id: str) -> Path:
    return WorksheetPath / f"{order_id}.json"


def _empty_store(order_id: str) -> dict[str, Any]:
    return {
        "version": 1,
        "order_id": order_id,
        "updated_at": None,
        "revision": 0,
        "edits": {},  # excel_row(str) -> {field: value}
        "added_rows": [],  # full row dicts with row_id
        "cancelled": {},  # row_key -> {reason, at, replaces?}
        "excluded_ocr": [],  # [{document_id, row_id, reason, at, match_id?}]
        "desk_reviewed": {},  # row_key -> {at, field}
        "history": [],
        "undo_stack": [],
    }


def load_worksheet_store(order_id: str) -> dict[str, Any]:
    path = _worksheet_path(order_id)
    if not path.is_file():
        return _empty_store(order_id)
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("edits", {})
    data.setdefault("added_rows", [])
    data.setdefault("cancelled", {})
    data.setdefault("excluded_ocr", [])
    data.setdefault("desk_reviewed", {})
    data.setdefault("history", [])
    data.setdefault("undo_stack", [])
    data.setdefault("revision", 0)
    return data


def _norm_supplier_label(value: Any) -> str:
    from .supplier_alias import strip_supplier_scan_suffix

    text = str(value or "")
    text = (
        text.replace(".pdf", "")
        .replace(".PDF", "")
        .replace(" ", "")
        .replace("_", "")
        .replace("-", "")
        .replace("·", "")
    )
    text = strip_supplier_scan_suffix(text)
    return text.casefold()


def _supplier_has_pdf(supplier: str, pdf_documents: list[dict[str, Any]] | None) -> bool:
    from .supplier_alias import split_supplier_parts, suppliers_name_similar

    needle = _norm_supplier_label(supplier)
    if not needle or not pdf_documents:
        return False
    for doc in pdf_documents:
        raw = str(doc.get("filename") or doc.get("stem") or "")
        stem = _norm_supplier_label(raw)
        if not stem:
            continue
        if stem == needle or suppliers_name_similar(stem, needle):
            return True
        # Compound uploads: "버튼,깜장콩.pdf" matches either part.
        for part in split_supplier_parts(raw):
            part_key = _norm_supplier_label(part)
            if part_key and (
                part_key == needle or suppliers_name_similar(part_key, needle)
            ):
                return True
    return False


def _ocr_exclude_key(document_id: Any, row_id: Any) -> str:
    return f"{document_id}::{row_id}"


def _excluded_ocr_keys(store: dict[str, Any]) -> set[str]:
    keys: set[str] = set()
    for item in store.get("excluded_ocr") or []:
        keys.add(_ocr_exclude_key(item.get("document_id"), item.get("row_id")))
    return keys


def _supplier_name_from_ocr(ocr: dict[str, Any] | None) -> str:
    if not ocr:
        return ""
    return str(ocr.get("supplier") or ocr.get("supplier_display_name") or "").strip()


def collect_unregistered_ocr_products(
    *,
    match: dict[str, Any] | None,
    store: dict[str, Any],
) -> list[dict[str, Any]]:
    """Janggi OCR products with no order Excel candidate (status=unmatched)."""
    if not match:
        return []
    excluded = _excluded_ocr_keys(store)
    out: list[dict[str, Any]] = []
    for item in match.get("matches") or []:
        if item.get("status") != "unmatched":
            continue
        if item.get("disposition") == "non_order":
            continue
        ocr = item.get("ocr_product") or {}
        doc_id = ocr.get("document_id")
        row_id = ocr.get("row_id")
        if _ocr_exclude_key(doc_id, row_id) in excluded:
            continue
        supplier = _supplier_name_from_ocr(ocr) or str(
            (item.get("order_row") or {}).get("supplier") or ""
        ).strip()
        out.append(
            {
                "match_id": item.get("match_id"),
                "status": "order_unregistered",
                "supplier": supplier,
                "product_name": ocr.get("product_name"),
                "product_code": ocr.get("product_code")
                or ocr.get("style_code")
                or ocr.get("code"),
                "color": ocr.get("color"),
                "size": ocr.get("size"),
                "quantity": ocr.get("quantity"),
                "document_id": doc_id,
                "row_id": row_id,
                "filename": ocr.get("filename"),
                "page_number": ocr.get("page_number") or ocr.get("page") or 1,
                "combined_text": ocr.get("combined_text"),
                "reasons": list(item.get("reasons") or []),
                "link_status": "발주 미등록",
            }
        )
    return out


def _as_row_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _row_received_empty(row: dict[str, Any]) -> bool:
    recv = row.get("received_qty")
    if recv is None or recv == "":
        return True
    try:
        return int(recv) == 0
    except (TypeError, ValueError):
        return True


def row_needs_desk_review(row: dict[str, Any], *, has_janggi: bool) -> bool:
    """검수 = 장끼 있음 + 발주≥1 + 입고 빈칸(또는 검수/옵션연결/게이트).

    발주0·미송만 있는 행은 당일 입고 검수 대상이 아니다.
    """
    if row.get("row_status") not in {None, "active"}:
        return False
    status = str(row.get("desk_status") or "")
    if status in {"정상 입고", "검수 완료", "미송", "교환"}:
        return False
    if status in {"검수 필요", "발주 옵션 연결"} or row.get("receive_gate_blocked"):
        return True
    if not has_janggi:
        return False
    if _as_row_int(row.get("order_qty")) < 1:
        return False
    return _row_received_empty(row)


def compute_supplier_statuses(
    *,
    suppliers: list[str],
    rows: list[dict[str, Any]],
    match: dict[str, Any] | None,
    receiving: dict[str, Any] | None,
    pdf_documents: list[dict[str, Any]] | None,
    unregistered: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Classify each order supplier as ok / review / missing_pdf."""
    from .supplier_alias import suppliers_equivalent

    del receiving  # pipeline review_required must not keep sidebar yellow after desk is clear

    unreg_labels: list[str] = []
    for item in unregistered:
        label = str(item.get("supplier") or "").strip()
        if label:
            unreg_labels.append(label)

    ocr_suppliers: set[str] = set()
    pending_suppliers: set[str] = set()
    if match:
        for item in match.get("matches") or []:
            if item.get("disposition") == "non_order":
                continue
            ocr = item.get("ocr_product") or {}
            name = _supplier_name_from_ocr(ocr) or str(
                (item.get("order_row") or {}).get("supplier") or ""
            ).strip()
            if not name:
                continue
            if ocr:
                ocr_suppliers.add(name)
        for item in match.get("pending_ocr_products") or []:
            name = _supplier_name_from_ocr(item)
            if name:
                pending_suppliers.add(name)
                ocr_suppliers.add(name)

    def _label_hits_supplier(label: str, order_name: str) -> bool:
        return bool(label) and suppliers_equivalent(label, order_name)

    results: list[dict[str, Any]] = []
    for name in suppliers:
        active = [
            r
            for r in rows
            if str(r.get("supplier") or "").strip() == name and r.get("row_status") == "active"
        ]
        unregistered_count = sum(
            1 for label in unreg_labels if _label_hits_supplier(label, name)
        )
        has_pdf = _supplier_has_pdf(name, pdf_documents)
        has_ocr = any(_label_hits_supplier(label, name) for label in ocr_suppliers)
        has_janggi = has_pdf or has_ocr
        desk_review = sum(1 for r in active if row_needs_desk_review(r, has_janggi=has_janggi))

        def _is_done(r: dict[str, Any]) -> bool:
            # 미송/교환도 작업대에서 처리 끝난 상태로 본다 (필터 초록 전환).
            return r.get("desk_status") in {"정상 입고", "검수 완료", "미송", "교환"}

        linked = sum(1 for r in active if int(r.get("ocr_link_count") or 0) > 0)
        open_desk = desk_review > 0
        open_pending = any(_label_hits_supplier(label, name) for label in pending_suppliers)
        # 장끼는 있는데 발주≥1 행이 아직 미연결·미착수.
        never_started = (
            has_janggi
            and not open_desk
            and linked == 0
            and any(
                _as_row_int(r.get("order_qty")) >= 1 and not _is_done(r)
                for r in active
            )
        )

        if not has_janggi:
            status = "missing_pdf"
            label = "장끼없음"
            review_count = 0
        elif open_desk or open_pending or never_started:
            # 실제 검수 행·대기 OCR·발주≥1 미착수만 노랑.
            # 발주 미등록 OCR 잔여는 건수만 별도 표시하고 정상등록을 막지 않음.
            status = "review"
            label = "검수필요"
            review_count = max(1, desk_review)
            if open_pending or never_started:
                review_count = max(review_count, 1)
        else:
            status = "ok"
            label = "정상등록"
            review_count = 0

        results.append(
            {
                "name": name,
                "status": status,
                "label": label,
                "review_count": int(review_count) if status == "review" else 0,
                "unregistered_count": unregistered_count,
                "has_pdf": has_pdf,
                "has_ocr": has_ocr,
                "total": len(active),
            }
        )

    # 장끼없음은 목록 하단으로 (작업 대상이 위에 오도록).
    tone_rank = {"review": 0, "ok": 1, "missing_pdf": 2}
    results.sort(
        key=lambda item: (
            tone_rank.get(str(item.get("status") or ""), 9),
            str(item.get("name") or ""),
        )
    )
    return results


def exclude_ocr_product(
    order_id: str,
    *,
    document_id: str,
    row_id: str,
    reason: str,
    match_id: str | None = None,
) -> dict[str, Any]:
    store = load_worksheet_store(order_id)
    excluded = list(store.get("excluded_ocr") or [])
    key = _ocr_exclude_key(document_id, row_id)
    excluded = [
        item
        for item in excluded
        if _ocr_exclude_key(item.get("document_id"), item.get("row_id")) != key
    ]
    entry = {
        "document_id": document_id,
        "row_id": row_id,
        "reason": reason,
        "match_id": match_id,
        "at": _now(),
    }
    excluded.append(entry)
    store["excluded_ocr"] = excluded
    _push_history(
        store,
        action="exclude_ocr",
        row_key=key,
        field="excluded_ocr",
        before=None,
        after=entry,
        undo={"type": "exclude_ocr", "key": key},
    )
    _save_store(store)
    return entry


def resolve_order_row_for_link(order_id: str, excel_row: int) -> dict[str, Any] | None:
    """Resolve original workbook row or worksheet-added row (negative excel_row)."""
    order = get_order_workbook(order_id)
    selected = next(
        (row for row in (order.get("rows") or []) if int(row.get("excel_row") or 0) == int(excel_row)),
        None,
    )
    if selected is not None:
        return selected
    store = load_worksheet_store(order_id)
    for added in store.get("added_rows") or []:
        try:
            if int(added.get("excel_row")) == int(excel_row):
                row = {key: added.get(key) for key in ORDER_COLUMN_KEYS}
                row["excel_row"] = added.get("excel_row")
                row["row_id"] = added.get("row_id")
                row["origin"] = "added"
                return row
        except (TypeError, ValueError):
            continue
    return None


def _save_store(store: dict[str, Any]) -> dict[str, Any]:
    store["updated_at"] = _now()
    store["revision"] = int(store.get("revision") or 0) + 1
    path = _worksheet_path(str(store["order_id"]))
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return store


def _row_key_original(excel_row: int) -> str:
    return f"excel:{int(excel_row)}"


def _row_key_added(row_id: str) -> str:
    return f"added:{row_id}"


def _push_history(
    store: dict[str, Any],
    *,
    action: str,
    row_key: str,
    field: str | None = None,
    before: Any = None,
    after: Any = None,
    undo: dict[str, Any] | None = None,
) -> None:
    entry = {
        "id": str(uuid.uuid4()),
        "at": _now(),
        "action": action,
        "row_key": row_key,
        "field": field,
        "before": before,
        "after": after,
    }
    history = list(store.get("history") or [])
    history.append(entry)
    store["history"] = history[-500:]
    if undo is not None:
        stack = list(store.get("undo_stack") or [])
        stack.append(undo)
        store["undo_stack"] = stack[-100:]


def _base_rows(order: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in order.get("rows") or []:
        row = {key: raw.get(key) for key in ORDER_COLUMN_KEYS}
        row["excel_row"] = raw.get("excel_row")
        row["row_id"] = _row_key_original(int(raw["excel_row"]))
        row["origin"] = "original"
        row["row_status"] = "active"
        rows.append(row)
    return rows


def build_worksheet_view(
    order_id: str,
    *,
    match: dict[str, Any] | None = None,
    receiving: dict[str, Any] | None = None,
    pdf_documents: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    order = get_order_workbook(order_id)
    store = load_worksheet_store(order_id)
    edits: dict[str, dict[str, Any]] = store.get("edits") or {}
    cancelled: dict[str, Any] = store.get("cancelled") or {}

    rows: list[dict[str, Any]] = []
    for base in _base_rows(order):
        key = str(base["row_id"])
        patch = edits.get(str(base["excel_row"])) or edits.get(key) or {}
        merged = {**base, **{k: v for k, v in patch.items() if k in EDITABLE_FIELDS | READ_ONLY_FIELDS}}
        if key in cancelled:
            merged["row_status"] = str(cancelled[key].get("status") or "cancelled")
            merged["cancel_reason"] = cancelled[key].get("reason")
        rows.append(merged)

    for added in store.get("added_rows") or []:
        aid = str(added.get("row_id"))
        key = _row_key_added(aid)
        row = {key: added.get(key) for key in ORDER_COLUMN_KEYS}
        row["excel_row"] = added.get("excel_row")
        row["row_id"] = key
        row["origin"] = "added"
        row["row_status"] = "active"
        if key in cancelled:
            row["row_status"] = str(cancelled[key].get("status") or "cancelled")
            row["cancel_reason"] = cancelled[key].get("reason")
        rows.append(row)

    # Enrich from match / receiving
    by_excel: dict[int, list[dict[str, Any]]] = {}
    if match:
        for item in match.get("matches") or []:
            order_row = item.get("order_row") or {}
            excel_row = order_row.get("excel_row")
            if excel_row is None:
                continue
            by_excel.setdefault(int(excel_row), []).append(item)

    recv_by_excel: dict[int, dict[str, Any]] = {}
    if receiving:
        for line in receiving.get("lines") or []:
            excel_row = line.get("excel_row")
            if excel_row is None:
                continue
            # Prefer CSV-primary / aggregated line; else keep gate/review signal.
            key = int(excel_row)
            existing = recv_by_excel.get(key)
            if existing is None:
                recv_by_excel[key] = line
            elif line.get("include_in_receiving_csv"):
                recv_by_excel[key] = line
            elif line.get("review_required") and not existing.get("include_in_receiving_csv"):
                recv_by_excel[key] = line

    desk_reviewed = store.get("desk_reviewed") or {}

    for row in rows:
        excel_row = row.get("excel_row")
        status_label = "발주"
        link_count = 0
        ocr_links: list[dict[str, Any]] = []
        row_key = str(row.get("row_id") or "")
        is_desk_reviewed = bool(desk_reviewed.get(row_key))
        if excel_row is not None:
            matches = by_excel.get(int(excel_row)) or []
            link_count = len(matches)
            for item in matches:
                ocr = item.get("ocr_product") or {}
                ocr_links.append(
                    {
                        "match_id": item.get("match_id"),
                        "status": item.get("status"),
                        "document_id": ocr.get("document_id"),
                        "row_id": ocr.get("row_id"),
                        "filename": ocr.get("filename"),
                        "product_name": ocr.get("product_name"),
                        "color": ocr.get("color"),
                        "size": ocr.get("size"),
                        "quantity": ocr.get("quantity"),
                        "combined_text": ocr.get("combined_text"),
                        "confidence_tier": item.get("confidence_tier"),
                        "match_reasons": list(item.get("reasons") or []),
                        "option_score_detail": item.get("option_score_detail"),
                        "candidate_scores": list(item.get("candidate_scores") or [])[:5],
                        "suggested_order_row": item.get("suggested_order_row"),
                    }
                )
            line = recv_by_excel.get(int(excel_row))
            if line:
                # Prefer desk cell edit over pipeline-computed receive qty.
                desk_received = False
                desk_patch: dict[str, Any] = {}
                if row.get("origin") == "original" and excel_row is not None:
                    desk_patch = (
                        edits.get(str(excel_row))
                        or edits.get(str(row.get("row_id")))
                        or {}
                    )
                    desk_received = "received_qty" in desk_patch
                if desk_received:
                    # Always keep the operator-entered qty (never let pipeline/미송 reset to 0).
                    row["received_qty"] = desk_patch.get("received_qty")
                elif (
                    line.get("received_qty") is not None
                    and row.get("origin") == "original"
                ):
                    row["received_qty"] = line.get("received_qty")
                # Desk 「미송」= 발주엑셀 기존미송. Pipeline final missing
                # (발주+기존미송−입고) is export-only — never overwrite the sheet column.
                # Overwriting made 라원 (excel 미송1 + 입고1) show 미송0 → false 불량교환.
                proc = str(line.get("process_status") or "")
                # 당일 미송(미입고)만 여기. 미송분 발송/M- 는 include_in_receiving_csv → 정상 입고.
                zero_receive_misong = proc in {
                    "misong_m_plus",
                    "misong_marker",
                } or (
                    proc.endswith("not_received")
                    and "received" not in proc
                    and not line.get("include_in_receiving_csv")
                )
                gate = line.get("receive_gate") if isinstance(line.get("receive_gate"), dict) else None
                row["receive_gate"] = gate
                gate_blocked = bool(gate and gate.get("ok") is False) or any(
                    str(reason).startswith("receive_gate_") and reason != "receive_gate_passed"
                    for reason in (line.get("reasons") or [])
                )
                row["receive_gate_blocked"] = gate_blocked
                if gate_blocked and not desk_received:
                    # Do not leave a bad auto qty on the desk while gate asks for review.
                    row["received_qty"] = None
                if line.get("review_required") and not desk_received and not is_desk_reviewed:
                    status_label = "검수 필요"
                elif zero_receive_misong and not desk_received:
                    status_label = "미송"
                    # 미송표시 → 입고수량 0 (장끼없음 구두확인 목록에서 제외되도록).
                    if row.get("origin") == "original":
                        row["received_qty"] = 0
                elif "exchange" in proc and not desk_received:
                    status_label = "교환"
                elif line.get("include_in_receiving_csv") or (
                    desk_received and _as_row_int(row.get("received_qty")) > 0
                ):
                    status_label = "정상 입고"
                elif link_count:
                    status_label = "발주 옵션 연결"
            elif link_count:
                status_label = "발주 옵션 연결"
        if row.get("row_status") in {"cancelled", "replaced"}:
            status_label = "취소" if row.get("row_status") == "cancelled" else "대체됨"
        elif is_desk_reviewed and status_label in {
            "검수 필요",
            "발주",
            "발주 옵션 연결",
        }:
            # Excel desk edits stand in for the old "검수하기" confirm action.
            status_label = "검수 완료"
            # 검수만 되고 입고가 0으로 남은 경우에도 desk edit 값을 다시 고정.
            if row.get("origin") == "original" and excel_row is not None:
                desk_patch = (
                    edits.get(str(excel_row)) or edits.get(str(row.get("row_id"))) or {}
                )
                if "received_qty" in desk_patch:
                    row["received_qty"] = desk_patch.get("received_qty")
        row["desk_status"] = status_label
        row["desk_reviewed"] = is_desk_reviewed
        row["ocr_link_count"] = link_count
        row["ocr_links"] = ocr_links

    columns = [
        {"key": key, "label": ORDER_COLUMN_LABELS[key], "editable": key in EDITABLE_FIELDS}
        for key in ORDER_COLUMN_KEYS
    ]
    columns.extend(
        [
            {"key": "desk_status", "label": "처리상태", "editable": False},
            {"key": "ocr_link_count", "label": "OCR연결", "editable": False},
        ]
    )

    suppliers = sorted(
        {
            str(row.get("supplier") or "").strip()
            for row in rows
            if row.get("supplier") and row.get("row_status") == "active"
        }
    )

    unregistered = collect_unregistered_ocr_products(match=match, store=store)
    # Fast patch responses omit pdf_documents; skip status list so the client
    # keeps the last enriched sidebar instead of marking every supplier 장끼없음.
    supplier_statuses: list[dict[str, Any]] = []
    if pdf_documents is not None and (match is not None or receiving is not None or pdf_documents):
        supplier_statuses = compute_supplier_statuses(
            suppliers=suppliers,
            rows=rows,
            match=match,
            receiving=receiving,
            pdf_documents=pdf_documents,
            unregistered=unregistered,
        )

    # 입고 > 발주+미송 이면 초과분을 불량교환으로 본다. 발주0·미송0 + 입고≥1 도 같은 식.
    defect_exchange_rows: list[dict[str, Any]] = []
    for row in rows:
        if row.get("row_status") != "active":
            continue
        try:
            order_qty = int(row.get("order_qty") or 0)
            missing_qty = int(row.get("missing_qty") or 0)
            received_qty = int(row.get("received_qty") or 0)
        except (TypeError, ValueError):
            continue
        excess = received_qty - (order_qty + missing_qty)
        if received_qty >= 1 and excess > 0:
            defect_exchange_rows.append(
                {
                    "row_id": row.get("row_id"),
                    "excel_row": row.get("excel_row"),
                    "supplier": row.get("supplier"),
                    "product_name": row.get("product_name"),
                    "option": row.get("option"),
                    "received_qty": received_qty,
                    "defect_qty": excess,
                    "exchange_qty": row.get("exchange_qty") or 0,
                    "label": "불량교환",
                }
            )

    # 발주수량>0 + 장끼없음 → 오전 구두거래 확인 목록 (이름만, 복사용).
    # 설화·바이엘르협력업체는 예외(강제 0)라 목록에 넣지 않음.
    misong_confirm_suppliers: list[str] = []
    for item in supplier_statuses:
        if item.get("status") != "missing_pdf":
            continue
        name = str(item.get("name") or "").strip()
        if not name or is_misong_force_zero_supplier(name):
            continue
        has_order_qty = False
        for row in rows:
            if row.get("row_status") != "active":
                continue
            if str(row.get("supplier") or "").strip() != name:
                continue
            try:
                if int(row.get("order_qty") or 0) > 0:
                    has_order_qty = True
                    break
            except (TypeError, ValueError):
                continue
        if has_order_qty:
            misong_confirm_suppliers.append(name)

    return {
        "order_id": order_id,
        "filename": order.get("filename"),
        "sheet_name": order.get("sheet_name"),
        "revision": store.get("revision") or 0,
        "updated_at": store.get("updated_at"),
        "columns": columns,
        "rows": rows,
        "suppliers": suppliers,
        "supplier_statuses": supplier_statuses,
        "unregistered_ocr_products": unregistered,
        "defect_exchange_rows": defect_exchange_rows,
        "misong_confirm_suppliers": misong_confirm_suppliers,
        "history": list(store.get("history") or [])[-50:],
        "can_undo": bool(store.get("undo_stack")),
        "stats": {
            "total": len(rows),
            "active": sum(1 for r in rows if r.get("row_status") == "active"),
            "cancelled": sum(1 for r in rows if r.get("row_status") != "active"),
            "added": sum(1 for r in rows if r.get("origin") == "added"),
            "linked": sum(1 for r in rows if int(r.get("ocr_link_count") or 0) > 0),
            "unregistered_ocr": len(unregistered),
            "defect_exchange": len(defect_exchange_rows),
            "misong_confirm": len(misong_confirm_suppliers),
        },
    }


def save_misong_confirm_selection(
    order_id: str,
    *,
    keep_suppliers: list[str] | None = None,
    zero_suppliers: list[str] | None = None,
) -> dict[str, Any]:
    """미송확인 체크 결과만 저장. 발주수량 desk 값은 건드리지 않는다.

    미송/완료엑셀 계산 시에만 미체크 거래처 발주를 0으로 취급한다.
    """
    from .supplier_alias import normalize_supplier_name

    keep = sorted(
        {
            normalize_supplier_name(name)
            for name in (keep_suppliers or [])
            if str(name or "").strip()
        }
    )
    zero = sorted(
        {
            normalize_supplier_name(name)
            for name in (zero_suppliers or [])
            if str(name or "").strip() and normalize_supplier_name(name) not in keep
        }
    )
    store = load_worksheet_store(order_id)
    store["misong_confirm"] = {
        "keep_suppliers": keep,
        "zero_suppliers": zero,
        "updated_at": _now(),
    }
    _save_store(store)
    return {"order_id": order_id, "keep_suppliers": keep, "zero_suppliers": zero}


def misong_zero_supplier_keys(store: dict[str, Any] | None) -> set[str]:
    conf = (store or {}).get("misong_confirm") or {}
    return {str(k) for k in (conf.get("zero_suppliers") or []) if str(k).strip()}


def restore_misong_wiped_order_qty(order_id: str) -> dict[str, Any]:
    """Undo only misong_confirm bulk wipes — never erase intentional desk order_qty=0 edits.

    Operators set 발주수량 to 0 for order lines that never went on the janggi
    (not true 미송). Those cell_edit patches must survive misong/complete export.
    """
    store = load_worksheet_store(order_id)
    edits = dict(store.get("edits") or {})
    wiped_keys: set[str] = set()
    for entry in store.get("history") or []:
        if entry.get("action") != "misong_confirm_zero_order":
            continue
        row_key = str(entry.get("row_key") or "")
        if row_key.startswith("excel:"):
            wiped_keys.add(row_key.split(":", 1)[1])

    restored = 0
    for excel_key in list(edits.keys()):
        cell = edits.get(excel_key)
        if not isinstance(cell, dict):
            continue
        # Only rows zeroed by misong-confirm bulk action — not manual desk edits.
        if excel_key not in wiped_keys:
            continue
        if "order_qty" not in cell and "missing_qty" not in cell:
            continue
        new_cell = dict(cell)
        new_cell.pop("order_qty", None)
        # force-zero 거래처용으로 같이 박아 둔 missing_qty=0 도 원복
        if new_cell.get("missing_qty") == 0:
            new_cell.pop("missing_qty", None)
        if new_cell:
            edits[excel_key] = new_cell
        else:
            edits.pop(excel_key, None)
        restored += 1

    # added_rows 도 history 기준으로 되돌릴 before 값이 있으면 복구
    added_by_id = {str(r.get("row_id")): r for r in store.get("added_rows") or []}
    for entry in store.get("history") or []:
        if entry.get("action") != "misong_confirm_zero_order":
            continue
        row_key = str(entry.get("row_key") or "")
        if not row_key.startswith("added:"):
            continue
        aid = row_key.split(":", 1)[1]
        target = added_by_id.get(aid)
        if target is None:
            continue
        if target.get("order_qty") == 0 and entry.get("before") not in (None, 0):
            target["order_qty"] = entry.get("before")
            restored += 1

    store["edits"] = edits
    store["added_rows"] = list(added_by_id.values())
    _save_store(store)
    return {"order_id": order_id, "restored_edits": restored}


def patch_cells(
    order_id: str,
    *,
    patches: list[dict[str, Any]],
    expected_revision: int | None = None,
) -> dict[str, Any]:
    store = load_worksheet_store(order_id)
    if expected_revision is not None and int(store.get("revision") or 0) != int(expected_revision):
        raise ValueError(
            f"revision_conflict: expected {expected_revision}, got {store.get('revision')}"
        )
    order = get_order_workbook(order_id)
    base_by_excel = {int(r["excel_row"]): r for r in order.get("rows") or []}
    added_by_id = {str(r.get("row_id")): r for r in store.get("added_rows") or []}

    desk_reviewed = dict(store.get("desk_reviewed") or {})

    for patch in patches:
        row_id = str(patch.get("row_id") or "")
        field = str(patch.get("field") or "")
        value = patch.get("value")
        if field not in EDITABLE_FIELDS:
            raise ValueError(f"필드 '{field}'는 직접 수정할 수 없습니다.")
        if field == "barcode" and value not in (None, ""):
            _assert_barcode_unique(store, order, str(value), exclude_row_id=row_id)

        if row_id.startswith("excel:"):
            excel_row = int(row_id.split(":", 1)[1])
            base = base_by_excel.get(excel_row)
            if base is None:
                raise ValueError(f"원본 행을 찾을 수 없습니다: {excel_row}")
            before = (store.get("edits") or {}).get(str(excel_row), {}).get(
                field, base.get(field)
            )
            edits = dict(store.get("edits") or {})
            cell_edits = dict(edits.get(str(excel_row)) or {})
            cell_edits[field] = value
            edits[str(excel_row)] = cell_edits
            store["edits"] = edits
            # Desk edit replaces separate "검수하기": mark option as review-complete.
            desk_reviewed[row_id] = {"at": _now(), "field": field}
            _push_history(
                store,
                action="cell_edit",
                row_key=row_id,
                field=field,
                before=before,
                after=value,
                undo={
                    "type": "cell_edit",
                    "row_id": row_id,
                    "field": field,
                    "value": before,
                },
            )
        elif row_id.startswith("added:"):
            aid = row_id.split(":", 1)[1]
            target = added_by_id.get(aid)
            if target is None:
                raise ValueError("추가 행을 찾을 수 없습니다.")
            before = target.get(field)
            target[field] = value
            desk_reviewed[row_id] = {"at": _now(), "field": field}
            _push_history(
                store,
                action="cell_edit",
                row_key=row_id,
                field=field,
                before=before,
                after=value,
                undo={
                    "type": "cell_edit",
                    "row_id": row_id,
                    "field": field,
                    "value": before,
                },
            )
        else:
            raise ValueError(f"알 수 없는 행 ID: {row_id}")

    store["desk_reviewed"] = desk_reviewed
    store["added_rows"] = list(added_by_id.values())
    _save_store(store)
    return build_worksheet_view(order_id)


def _assert_barcode_unique(
    store: dict[str, Any],
    order: dict[str, Any],
    barcode: str,
    *,
    exclude_row_id: str,
) -> None:
    needle = barcode.strip()
    if not needle:
        return
    edits = store.get("edits") or {}
    for row in order.get("rows") or []:
        key = _row_key_original(int(row["excel_row"]))
        if key == exclude_row_id:
            continue
        patched = (edits.get(str(row["excel_row"])) or {}).get("barcode", row.get("barcode"))
        if str(patched or "").strip() == needle:
            raise ValueError(f"바코드 중복: {needle}")
    for row in store.get("added_rows") or []:
        key = _row_key_added(str(row.get("row_id")))
        if key == exclude_row_id:
            continue
        if str(row.get("barcode") or "").strip() == needle:
            raise ValueError(f"바코드 중복: {needle}")


def add_row(
    order_id: str,
    *,
    values: dict[str, Any],
    duplicate_from: str | None = None,
) -> dict[str, Any]:
    store = load_worksheet_store(order_id)
    order = get_order_workbook(order_id)
    source: dict[str, Any] = {}
    if duplicate_from:
        view = build_worksheet_view(order_id)
        source_row = next(
            (r for r in view["rows"] if r.get("row_id") == duplicate_from), None
        )
        if source_row is None:
            raise ValueError("복제할 행을 찾을 수 없습니다.")
        source = {k: source_row.get(k) for k in ORDER_COLUMN_KEYS}

    raw_id = str(uuid.uuid4())
    # Synthetic excel_row for added rows: negative descending ids
    next_excel = -1 - len(store.get("added_rows") or [])
    new_row = {key: source.get(key) for key in ORDER_COLUMN_KEYS}
    for key, value in (values or {}).items():
        if key in EDITABLE_FIELDS:
            new_row[key] = value
    new_row["excel_row"] = next_excel
    new_row["row_id"] = raw_id
    new_row["origin"] = "added"
    new_row["received_qty"] = None
    # Duplicates must not inherit OCR/receive history; barcode left blank until user sets a unique one.
    if duplicate_from:
        new_row["barcode"] = values.get("barcode") if values and values.get("barcode") else None
        new_row["missing_qty"] = values.get("missing_qty") if values and "missing_qty" in values else 0
        new_row["exchange_qty"] = values.get("exchange_qty") if values and "exchange_qty" in values else 0
    if not new_row.get("supplier") or not new_row.get("product_name"):
        raise ValueError("공급처명과 사입상품명은 필수입니다.")
    if new_row.get("barcode"):
        _assert_barcode_unique(
            store, order, str(new_row["barcode"]), exclude_row_id=_row_key_added(raw_id)
        )
    elif not duplicate_from:
        raise ValueError("바코드번호는 필수입니다. (자동 생성하지 않습니다)")

    added = list(store.get("added_rows") or [])
    added.append(new_row)
    store["added_rows"] = added
    _push_history(
        store,
        action="add_row" if not duplicate_from else "duplicate_row",
        row_key=_row_key_added(raw_id),
        after=new_row,
        undo={"type": "remove_added", "row_id": raw_id},
    )
    _save_store(store)
    return build_worksheet_view(order_id)


def cancel_row(
    order_id: str,
    *,
    row_id: str,
    reason: str | None = None,
    status: RowStatus = "cancelled",
) -> dict[str, Any]:
    store = load_worksheet_store(order_id)
    cancelled = dict(store.get("cancelled") or {})
    key = row_id if row_id.startswith("excel:") or row_id.startswith("added:") else row_id
    if not key.startswith("excel:") and not key.startswith("added:"):
        # allow bare uuid for added
        if any(str(r.get("row_id")) == row_id for r in store.get("added_rows") or []):
            key = _row_key_added(row_id)
        else:
            try:
                key = _row_key_original(int(row_id))
            except ValueError as exc:
                raise ValueError("행 ID가 올바르지 않습니다.") from exc
    cancelled[key] = {"status": status, "reason": reason, "at": _now()}
    store["cancelled"] = cancelled
    _push_history(
        store,
        action="cancel_row",
        row_key=key,
        after=status,
        undo={"type": "uncancel", "row_key": key},
    )
    _save_store(store)
    return build_worksheet_view(order_id)


def undo_last(order_id: str) -> dict[str, Any]:
    store = load_worksheet_store(order_id)
    stack = list(store.get("undo_stack") or [])
    if not stack:
        raise ValueError("취소할 작업이 없습니다.")
    action = stack.pop()
    store["undo_stack"] = stack
    atype = action.get("type")
    if atype == "cell_edit":
        # Apply without pushing another undo
        row_id = str(action["row_id"])
        field = str(action["field"])
        value = action.get("value")
        if row_id.startswith("excel:"):
            excel_row = row_id.split(":", 1)[1]
            edits = dict(store.get("edits") or {})
            cell = dict(edits.get(excel_row) or {})
            cell[field] = value
            edits[excel_row] = cell
            store["edits"] = edits
        elif row_id.startswith("added:"):
            aid = row_id.split(":", 1)[1]
            for row in store.get("added_rows") or []:
                if str(row.get("row_id")) == aid:
                    row[field] = value
                    break
    elif atype == "remove_added":
        rid = str(action.get("row_id"))
        store["added_rows"] = [
            r for r in (store.get("added_rows") or []) if str(r.get("row_id")) != rid
        ]
    elif atype == "uncancel":
        key = str(action.get("row_key"))
        cancelled = dict(store.get("cancelled") or {})
        cancelled.pop(key, None)
        store["cancelled"] = cancelled
    _push_history(store, action="undo", row_key=str(action.get("row_id") or action.get("row_key")))
    _save_store(store)
    return build_worksheet_view(order_id)


def active_order_rows_for_match(order_id: str) -> list[dict[str, Any]]:
    """Original + added active rows shaped like order index rows (for future match hooks)."""
    view = build_worksheet_view(order_id)
    out: list[dict[str, Any]] = []
    for row in view["rows"]:
        if row.get("row_status") != "active":
            continue
        out.append(
            {
                "excel_row": row.get("excel_row"),
                "barcode": row.get("barcode"),
                "supplier": row.get("supplier"),
                "product_name": row.get("product_name"),
                "option": row.get("option"),
                "order_qty": row.get("order_qty"),
                "missing_qty": row.get("missing_qty"),
                "exchange_qty": row.get("exchange_qty"),
                "received_qty": row.get("received_qty"),
                "option_memo3": row.get("option_memo3"),
                "option_grade": row.get("option_grade"),
                "option_memo2": row.get("option_memo2"),
                "desk_row_id": row.get("row_id"),
                "origin": row.get("origin"),
            }
        )
    return out
