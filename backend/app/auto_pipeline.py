from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from .ocr_batch import get_document_status
from .ocr_review import merge_review_view
from .order_excel import get_order_workbook
from .manual_order_qty import document_manual_done
from .order_match import (
    load_match_run,
    match_order_to_ocr,
    ocr_product_snapshot_from_review,
    override_match,
    rematch_preserving_manual_overrides,
)
from .receiving_export import build_export_bundle
from .receiving_rules import apply_receiving_rules


BackendPath = Path(__file__).resolve().parents[1]
PipelinePath = BackendPath / "storage" / "results" / "auto-pipelines"
PipelinePath.mkdir(parents=True, exist_ok=True)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _row_identity_key(
    *,
    document_id: str | None = None,
    row_id: str | None = None,
    match_id: str | None = None,
) -> str | None:
    """Stable unique key for exception dedupe. Prefer OCR row identity."""
    doc = str(document_id or "").strip()
    row = str(row_id or "").strip()
    if doc and row:
        return f"row:{doc}|{row}"
    mid = str(match_id or "").strip()
    if mid:
        return f"match:{mid}"
    return None


def _write_pipeline(payload: dict[str, Any]) -> dict[str, Any]:
    pipeline_id = str(payload.get("pipeline_id") or "")
    if not pipeline_id:
        raise ValueError("pipeline_id가 없습니다.")
    path = PipelinePath / f"{pipeline_id}.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return payload


def build_exceptions_from_live_state(
    *,
    match: dict[str, Any],
    receiving: dict[str, Any],
    document_ids: list[str],
    filename_by_id: dict[str, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Build deduped operator exceptions from live match + reviews + receiving.

    State mapping (A–E):
      A unmatched → kind=match status=unmatched
      B review_required → kind=match status=review_required
      C matched → no match exception
      D OCR review_required (not confirmed) → kind=ocr
      E receivable → not an exception

    One open exception per row identity. Priority: match A/B > OCR D > receiving.
    Confirmed OCR rows never emit OCR exceptions. Matched rows never emit A/B.
    """
    match_by_row: dict[str, dict[str, Any]] = {}
    matched_ids: set[str] = set()
    for item in match.get("matches") or []:
        status = item.get("status")
        mid = str(item.get("match_id") or "")
        if status == "matched" and mid:
            matched_ids.add(mid)
        ocr = item.get("ocr_product") or {}
        key = _row_identity_key(
            document_id=ocr.get("document_id"),
            row_id=ocr.get("row_id"),
            match_id=mid,
        )
        if key:
            match_by_row[key] = item

    # Live OCR review status by row — used to suppress completed exceptions.
    confirmed_row_keys: set[str] = set()
    ocr_by_row: dict[str, dict[str, Any]] = {}
    order_id = str(match.get("order_id") or "")
    supplier_to_doc: dict[str, dict[str, str | None]] = {}
    for document_id in document_ids:
        filename = filename_by_id.get(document_id)
        try:
            view = merge_review_view(
                document_id=document_id,
                filename=filename,
                dpi=200,
                source="rendered",
                page_number=1,
            )
        except FileNotFoundError:
            continue
        supplier_name = view.get("supplier_display_name")
        if supplier_name:
            supplier_to_doc[str(supplier_name).strip()] = {
                "document_id": document_id,
                "filename": filename,
            }
        candidate_count = int(view.get("product_row_candidate_count") or 0)
        # OCR-empty docs (모아모아): ask for manual order qty until saved.
        if candidate_count == 0:
            if order_id and document_manual_done(order_id, document_id):
                continue
            empty_key = f"row:{document_id}|manual-order-qty"
            ocr_by_row[empty_key] = {
                "kind": "ocr",
                "category": "ocr_empty_manual_qty",
                "document_id": document_id,
                "filename": filename,
                "row_id": None,
                "supplier": view.get("supplier_display_name"),
                "product_name": None,
                "color": None,
                "size": None,
                "quantity": None,
                "row_type": None,
                "raw_texts": [],
                "reasons": ["ocr_product_rows_empty_use_order_excel_qty"],
                "review_required": True,
            }
            continue
        for row in view.get("rows") or []:
            if row.get("row_candidate_status") != "candidate":
                continue
            row_id = row.get("row_id")
            key = _row_identity_key(document_id=document_id, row_id=row_id)
            if not key:
                continue
            # Operator confirm only (not auto_accepted). These leave the open-exception list.
            if row.get("user_status") == "confirmed":
                confirmed_row_keys.add(key)
            if row.get("confirmed") or row.get("user_status") == "confirmed":
                continue
            if not row.get("review_required"):
                continue
            fields = row.get("fields") or {}
            ocr_by_row[key] = {
                "kind": "ocr",
                "category": "ocr_review",
                "document_id": document_id,
                "filename": filename,
                "row_id": row_id,
                "supplier": view.get("supplier_display_name"),
                "product_name": (fields.get("product_name") or {}).get("value"),
                "color": (fields.get("color") or {}).get("value"),
                "size": (fields.get("size") or {}).get("value"),
                "quantity": (fields.get("quantity") or {}).get("value"),
                "row_type": row.get("row_type"),
                "raw_texts": row.get("raw_texts") or [],
                "reasons": row.get("review_reasons") or [],
                "review_required": True,
            }

    # Receiving lines keyed by match_id / row for residual receiving-only issues.
    receiving_by_key: dict[str, dict[str, Any]] = {}
    for line in receiving.get("lines") or []:
        mid = str(line.get("match_id") or "")
        if mid and mid in matched_ids and line.get("include_in_receiving_csv") and not line.get(
            "review_required"
        ):
            continue
        if not line.get("review_required") and line.get("include_in_receiving_csv"):
            continue
        if not (
            line.get("review_required")
            or (mid in matched_ids and not line.get("include_in_receiving_csv"))
        ):
            continue
        # Prefer row identity from the matching match item.
        match_item = next(
            (m for m in (match.get("matches") or []) if str(m.get("match_id") or "") == mid),
            None,
        )
        ocr = (match_item or {}).get("ocr_product") or {}
        key = _row_identity_key(
            document_id=ocr.get("document_id"),
            row_id=ocr.get("row_id"),
            match_id=mid or None,
        )
        if not key:
            # Unsafe to dedupe without identity — keep under synthetic key.
            key = f"receiving:{mid or id(line)}"
        receiving_by_key[key] = {
            "kind": "receiving",
            "category": "receiving_review",
            "match_id": mid or None,
            "document_id": ocr.get("document_id"),
            "row_id": ocr.get("row_id"),
            "filename": ocr.get("filename"),
            "supplier": line.get("supplier"),
            "product_name": line.get("product_name"),
            "option": line.get("option"),
            "process_status": line.get("process_status"),
            "reasons": line.get("reasons") or [],
            "review_required": bool(line.get("review_required")),
            "include_in_receiving_csv": bool(line.get("include_in_receiving_csv")),
        }

    exceptions: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _emit(key: str, payload: dict[str, Any]) -> None:
        if key in seen:
            return
        seen.add(key)
        exceptions.append(payload)

    # Priority 1: match A/B (never for matched C, never for operator-confirmed rows).
    for key, item in match_by_row.items():
        status = item.get("status")
        if status not in {"review_required", "unmatched"}:
            continue
        if key in confirmed_row_keys:
            # Operator already finished this row in exception review.
            continue
        ocr = item.get("ocr_product") or {}
        order_row = item.get("order_row") or {}
        category = "link_review" if status == "review_required" else "unlinked"
        _emit(
            key,
            {
                "kind": "match",
                "category": category,
                "match_id": item.get("match_id"),
                "status": status,
                "document_id": ocr.get("document_id"),
                "filename": ocr.get("filename"),
                "row_id": ocr.get("row_id"),
                "supplier": ocr.get("supplier"),
                "product_name": ocr.get("product_name"),
                "color": ocr.get("color"),
                "size": ocr.get("size"),
                "quantity": ocr.get("quantity"),
                "option": order_row.get("option"),
                "order_product_name": order_row.get("product_name"),
                "row_type": ocr.get("row_type"),
                "reasons": item.get("reasons") or [],
                "review_required": True,
                "candidate_order_rows": item.get("candidate_order_rows") or [],
            },
        )

    # Priority 2: OCR D for rows without open match exception.
    for key, payload in ocr_by_row.items():
        _emit(key, payload)

    # Priority 3: receiving residual only when same row not already listed / not operator-done.
    for key, payload in receiving_by_key.items():
        if key in confirmed_row_keys:
            continue
        _emit(key, payload)

    # Priority 4: order options absent from today's receipt — manual qty entry.
    # Only block the operator queue when there is order/미송 qty to decide.
    # Zero-qty catalog rows stay informational (do not inflate 검수 필요).
    for line in receiving.get("lines") or []:
        if line.get("process_status") != "order_qty_cleared":
            continue
        if line.get("source") == "manual_order_qty":
            continue
        if (line.get("received_qty") or 0) > 0 and line.get("include_in_receiving_csv"):
            continue
        order_qty = int(line.get("order_qty") or 0)
        existing_missing = int(line.get("existing_missing_qty") or 0)
        actionable = order_qty > 0 or existing_missing > 0
        excel_row = line.get("excel_row")
        supplier = str(line.get("supplier") or "").strip()
        doc_meta = supplier_to_doc.get(supplier) or {}
        key = f"absent:{excel_row or line.get('barcode') or id(line)}"
        _emit(
            key,
            {
                "kind": "receiving",
                "category": "absent_from_receipt_manual_qty",
                "match_id": None,
                "document_id": doc_meta.get("document_id"),
                "filename": doc_meta.get("filename"),
                "row_id": None,
                "excel_row": excel_row,
                "barcode": line.get("barcode"),
                "supplier": supplier,
                "product_name": line.get("product_name"),
                "option": line.get("option"),
                "order_qty": line.get("order_qty"),
                "process_status": line.get("process_status"),
                "reasons": line.get("reasons") or ["order_option_not_in_janggi"],
                "review_required": actionable,
                "manual_optional": True,
            },
        )

    # csv_skipped for KPI (matched but not in receiving CSV).
    csv_skipped: list[dict[str, Any]] = []
    for line in receiving.get("lines") or []:
        mid = str(line.get("match_id") or "")
        if mid not in matched_ids:
            continue
        if line.get("include_in_receiving_csv"):
            continue
        csv_skipped.append(
            {
                "supplier": line.get("supplier"),
                "product_name": line.get("product_name"),
                "option": line.get("option"),
                "process_status": line.get("process_status"),
                "reasons": line.get("reasons") or [],
                "review_required": bool(line.get("review_required")),
                "row_type": line.get("row_type"),
            }
        )

    return exceptions, csv_skipped


def _document_stats(
    *,
    match: dict[str, Any],
    document_ids: list[str],
    filename_by_id: dict[str, str],
) -> tuple[list[dict[str, Any]], int]:
    ocr_box_total = 0
    document_stats: list[dict[str, Any]] = []
    for document_id in document_ids:
        filename = filename_by_id.get(document_id)
        stat: dict[str, Any] = {
            "document_id": document_id,
            "filename": filename,
            "ocr_box_count": None,
            "product_candidate_count": 0,
            "usable": False,
        }
        try:
            view = merge_review_view(
                document_id=document_id,
                filename=filename,
                dpi=200,
                source="rendered",
                page_number=1,
            )
        except FileNotFoundError:
            document_stats.append(stat)
            continue
        candidates = [
            row
            for row in (view.get("rows") or [])
            if row.get("row_candidate_status") == "candidate"
        ]
        status = get_document_status(document_id) or {}
        box_count = status.get("item_count")
        if isinstance(box_count, int):
            ocr_box_total += box_count
            stat["ocr_box_count"] = box_count
        stat["product_candidate_count"] = len(candidates)
        document_stats.append(stat)

    usable_by_doc: dict[str, int] = {}
    for item in match.get("matches") or []:
        ocr = item.get("ocr_product") or {}
        doc_id = str(ocr.get("document_id") or "")
        if doc_id:
            usable_by_doc[doc_id] = usable_by_doc.get(doc_id, 0) + 1
    for stat in document_stats:
        stat["usable_row_count"] = usable_by_doc.get(str(stat["document_id"]), 0)
    return document_stats, ocr_box_total


def _build_summary(
    *,
    match: dict[str, Any],
    receiving: dict[str, Any],
    exceptions: list[dict[str, Any]],
    csv_skipped: list[dict[str, Any]],
    ocr_box_total: int,
) -> dict[str, Any]:
    match_summary = match.get("summary") or {}
    receiving_summary = receiving.get("summary") or {}

    janggi_candidates = int(
        match_summary.get("janggi_product_rows") or match_summary.get("ocr_product_rows") or 0
    )
    janggi_usable = int(match_summary.get("janggi_usable_rows") or match_summary.get("usable_ocr") or 0)
    janggi_linked = int(match_summary.get("janggi_linked_to_order") or match_summary.get("matched") or 0)
    janggi_link_review = int(
        match_summary.get("janggi_link_review_required") or match_summary.get("review_required") or 0
    )
    janggi_unlinked = int(
        match_summary.get("janggi_unlinked") or match_summary.get("unmatched") or 0
    )

    ocr_exception_count = sum(1 for item in exceptions if item.get("kind") == "ocr")
    match_exception_count = sum(1 for item in exceptions if item.get("kind") == "match")
    receiving_exception_count = sum(1 for item in exceptions if item.get("kind") == "receiving")
    # Align panel KPI with stored exception list (deduped).
    # Blocking = review_required True (excludes zero-qty absent catalog noise).
    blocking_exceptions = [
        item for item in exceptions if item.get("review_required") is not False
    ]
    exception_review = len(blocking_exceptions)
    manual_optional_count = sum(
        1
        for item in exceptions
        if item.get("category") == "absent_from_receipt_manual_qty"
        and item.get("review_required") is False
    )
    confidence = {"HIGH": 0, "MEDIUM": 0, "LOW": 0}
    for item in match.get("matches") or []:
        tier = str(item.get("confidence_tier") or "").upper()
        if tier not in confidence:
            status = item.get("status")
            reasons = item.get("reasons") or []
            if status == "matched" and (
                "auto_match_high_confidence" in reasons
                or "auto_match_score_gap" in reasons
                or "manual_match" in reasons
            ):
                tier = "HIGH"
            elif status == "matched" or status == "review_required":
                tier = "MEDIUM"
            else:
                tier = "LOW"
        if tier in confidence:
            confidence[tier] += 1

    return {
        "ocr_box_total": ocr_box_total,
        "product_candidate_rows": janggi_candidates,
        "janggi_product_rows": janggi_candidates,
        "janggi_usable_rows": janggi_usable,
        "usable_ocr": janggi_usable,
        "janggi_linked_to_order": janggi_linked,
        "janggi_link_review_required": janggi_link_review,
        "janggi_unlinked": janggi_unlinked,
        "janggi_extract_rate": match_summary.get("janggi_extract_rate"),
        "janggi_qty_extract_rate": match_summary.get("janggi_qty_extract_rate"),
        "janggi_qty_extracted": match_summary.get("janggi_qty_extracted"),
        "janggi_order_link_rate": match_summary.get("janggi_order_link_rate"),
        "auto_receive_rate": receiving_summary.get("auto_receive_rate"),
        "exception_review_rate": receiving_summary.get("exception_review_rate"),
        "exception_review_lines": exception_review,
        "receivable_lines": receiving_summary.get("receivable_lines"),
        "received_qty_total": receiving_summary.get("received_qty_total"),
        "missing_qty_total": receiving_summary.get("missing_qty_total"),
        "exchange_count": receiving_summary.get("exchange_count"),
        "order_rows_not_in_janggi": match_summary.get("order_rows_not_in_janggi")
        or match_summary.get("unmatched_order"),
        "ocr_product_rows": janggi_candidates,
        "auto_confirmable_ocr": match_summary.get("auto_confirmable_ocr"),
        "pending_ocr_not_ready": match_summary.get("pending_ocr_not_ready"),
        "order_rows": match_summary.get("order_rows"),
        "auto_matched_order_rows": janggi_linked,
        "match_review_required": janggi_link_review,
        "unmatched_order_rows": match_summary.get("order_rows_not_in_janggi")
        or match_summary.get("unmatched_order"),
        "receiving_review_required": receiving_exception_count,
        "csv_skipped_matched": len(csv_skipped),
        "exception_count": len(exceptions),
        "exception_count_blocking": exception_review,
        "exception_reason_total": exception_review,
        "manual_optional_count": manual_optional_count,
        "match_confidence": confidence,
        "ocr_exception_count": ocr_exception_count,
        "match_exception_count": match_exception_count,
        # Unique OCR/match rows needing a human decision (not inflated by multi-reason).
        "unique_human_match_rows": janggi_link_review + janggi_unlinked,
        "human_confirm_rows": match_summary.get("human_confirm_rows")
        or (janggi_link_review + janggi_unlinked),
        "learned_name_link_matched": match_summary.get("learned_name_link_matched") or 0,
        "option_or_ambiguous_review_rows": match_summary.get("option_or_ambiguous_review_rows")
        or 0,
        # Blocking queue still lists OCR + receiving + match; keep both metrics.
        "operator_action_required": exception_review,
        "operator_action_unique_match_rows": janggi_link_review + janggi_unlinked,
    }


def refresh_pipeline_work_state(
    pipeline_id: str | None = None,
    *,
    reapply_receiving: bool = True,
    rematch: bool = False,
) -> dict[str, Any]:
    """
    Rebuild exceptions + KPI summary from live match/reviews into an existing pipeline.
    Does not re-OCR or wipe reviews. When rematch=True, re-runs auto matching while
    preserving manual overrides.
    """
    from .processing_history import get_latest_pipeline, load_pipeline

    if pipeline_id:
        payload = load_pipeline(pipeline_id)
    else:
        latest = get_latest_pipeline()
        if latest is None:
            raise FileNotFoundError("저장된 파이프라인이 없습니다.")
        payload = latest

    match_run_id = str(payload.get("match_run_id") or "")
    if not match_run_id:
        raise ValueError("파이프라인에 match_run_id가 없습니다.")

    match = load_match_run(match_run_id)
    if rematch:
        order_id = str(payload.get("order_id") or match.get("order_id") or "")
        document_ids = list(payload.get("document_ids") or [])
        filename_by_id = dict(payload.get("filename_by_id") or {})
        if order_id and document_ids:
            match = rematch_preserving_manual_overrides(
                order_id=order_id,
                document_ids=document_ids,
                filename_by_id=filename_by_id,
                previous_match=match,
            )
            match_run_id = str(match.get("match_run_id") or match_run_id)
            payload["match_run_id"] = match_run_id
            reapply_receiving = True

    if reapply_receiving:
        receiving = apply_receiving_rules(match_run_id)
        payload["receiving_run_id"] = receiving.get("receiving_run_id")
    else:
        receiving = payload.get("receiving") or {}
        if not receiving and payload.get("receiving_run_id"):
            from .receiving_rules import load_receiving_run

            receiving = load_receiving_run(str(payload["receiving_run_id"]))

    document_ids = list(payload.get("document_ids") or [])
    filename_by_id = dict(payload.get("filename_by_id") or {})
    exceptions, csv_skipped = build_exceptions_from_live_state(
        match=match,
        receiving=receiving,
        document_ids=document_ids,
        filename_by_id=filename_by_id,
    )
    document_stats, ocr_box_total = _document_stats(
        match=match,
        document_ids=document_ids,
        filename_by_id=filename_by_id,
    )
    summary = _build_summary(
        match=match,
        receiving=receiving,
        exceptions=exceptions,
        csv_skipped=csv_skipped,
        ocr_box_total=ocr_box_total,
    )

    # Keep downloadable 완료/입고 files in sync with the latest receiving run.
    # Without this, UI can keep serving an early export (e.g. 33) after confirms
    # have already raised received totals (e.g. 78).
    export_meta = payload.get("export")
    if reapply_receiving and receiving.get("receiving_run_id"):
        try:
            export_meta = build_export_bundle(
                str(receiving["receiving_run_id"]),
                pdf_total=len(document_ids) or None,
                ocr_success=None,
                ocr_failed=None,
            )
            payload["export_id"] = export_meta.get("export_id")
            payload["export"] = export_meta
        except Exception:
            # Receiving/exceptions refresh must not fail because export IO failed.
            pass

    payload["match"] = match
    payload["receiving"] = receiving
    payload["exceptions"] = exceptions
    payload["csv_skipped"] = csv_skipped
    payload["document_stats"] = document_stats
    payload["summary"] = summary
    payload["updated_at"] = _now()
    payload["exceptions_synced_at"] = _now()
    return _write_pipeline(payload)


def _find_match_item(
    match: dict[str, Any],
    *,
    document_id: str,
    row_id: str,
) -> dict[str, Any] | None:
    for item in match.get("matches") or []:
        ocr = item.get("ocr_product") or {}
        if ocr.get("document_id") == document_id and ocr.get("row_id") == row_id:
            return item
    return None


def _promote_ocr_row_into_matches(
    match: dict[str, Any],
    *,
    document_id: str,
    row_id: str,
    filename: str | None = None,
) -> dict[str, Any]:
    """Ensure matches[] contains this OCR row (promote from pending or build from review)."""
    existing = _find_match_item(match, document_id=document_id, row_id=row_id)
    if existing is not None:
        return existing

    snapshot = None
    pending = list(match.get("pending_ocr_products") or [])
    for idx, item in enumerate(pending):
        if item.get("document_id") == document_id and item.get("row_id") == row_id:
            snapshot = dict(item)
            pending.pop(idx)
            match["pending_ocr_products"] = pending
            break
    if snapshot is None:
        for item in match.get("unmatched_ocr_products") or []:
            if item.get("document_id") == document_id and item.get("row_id") == row_id:
                snapshot = dict(item)
                break
    if snapshot is None:
        snapshot = ocr_product_snapshot_from_review(
            document_id=document_id,
            row_id=row_id,
            filename=filename,
        )
    if snapshot is None:
        raise FileNotFoundError("해당 OCR 행의 대조 항목을 찾을 수 없습니다.")

    # Prefer live confirmed fields when promoting.
    live = ocr_product_snapshot_from_review(
        document_id=document_id,
        row_id=row_id,
        filename=filename or snapshot.get("filename"),
    )
    if live:
        for key in (
            "product_name",
            "color",
            "size",
            "quantity",
            "row_type",
            "confirmed",
            "review_required",
            "decision",
            "auto_confirmable",
            "supplier",
            "supplier_status",
        ):
            if live.get(key) is not None:
                snapshot[key] = live[key]

    promoted = {
        "match_id": str(uuid.uuid4()),
        "status": "unmatched",
        "reasons": ["promoted_from_pending_for_manual_link"],
        "match_score": None,
        "direction": "janggi_to_order",
        "order_row": None,
        "ocr_product": snapshot,
        "candidate_order_rows": [],
        "candidate_ocr_products": [],
        "manual_override": None,
        "option_memory_notes": [],
    }
    matches = list(match.get("matches") or [])
    matches.append(promoted)
    match["matches"] = matches

    # Persist promotion before override_match reloads from disk.
    path = (
        Path(__file__).resolve().parents[1]
        / "storage"
        / "results"
        / "order-matches"
        / f"{match['match_run_id']}.json"
    )
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(match, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return promoted


def link_ocr_row_in_latest_pipeline(
    *,
    document_id: str,
    row_id: str,
    order_excel_row: int,
    pipeline_id: str | None = None,
) -> dict[str, Any]:
    """Persist manual order-option link for an OCR row, then refresh exceptions.

    Pending OCR rows (not yet in matches[]) are promoted first so confirm+link works.
    """
    from .processing_history import get_latest_pipeline, load_pipeline

    if pipeline_id:
        payload = load_pipeline(pipeline_id)
    else:
        latest = get_latest_pipeline()
        if latest is None:
            raise FileNotFoundError("저장된 파이프라인이 없습니다.")
        payload = latest

    match_run_id = str(payload.get("match_run_id") or "")
    if not match_run_id:
        raise ValueError("파이프라인에 match_run_id가 없습니다.")

    match = load_match_run(match_run_id)
    filename = (payload.get("filename_by_id") or {}).get(document_id)
    target = _find_match_item(match, document_id=document_id, row_id=row_id)
    if target is None:
        target = _promote_ocr_row_into_matches(
            match,
            document_id=document_id,
            row_id=row_id,
            filename=filename,
        )
    else:
        # Sync confirmed review fields onto the existing match OCR snapshot.
        live = ocr_product_snapshot_from_review(
            document_id=document_id,
            row_id=row_id,
            filename=filename,
        )
        if live and target.get("ocr_product"):
            ocr = dict(target["ocr_product"])
            for key in (
                "product_name",
                "color",
                "size",
                "quantity",
                "row_type",
                "confirmed",
                "review_required",
                "decision",
                "auto_confirmable",
            ):
                if live.get(key) is not None:
                    ocr[key] = live[key]
            target["ocr_product"] = ocr
            path = (
                Path(__file__).resolve().parents[1]
                / "storage"
                / "results"
                / "order-matches"
                / f"{match_run_id}.json"
            )
            temporary = path.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(match, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(path)

    override_match(
        match_run_id=match_run_id,
        match_id=str(target["match_id"]),
        order_excel_row=order_excel_row,
        ocr_document_id=document_id,
        ocr_row_id=row_id,
        clear=False,
    )
    refreshed = refresh_pipeline_work_state(
        str(payload.get("pipeline_id") or ""),
        reapply_receiving=True,
    )
    refreshed["match_linked"] = True
    refreshed["linked_document_id"] = document_id
    refreshed["linked_row_id"] = row_id
    return refreshed



def run_auto_receiving_pipeline(
    *,
    order_id: str,
    document_ids: list[str],
    filename_by_id: dict[str, str],
    create_export: bool = False,
) -> dict[str, Any]:
    """Run match → 미송/교환 calc (and optional export) without per-row UI confirms."""
    match = match_order_to_ocr(
        order_id=order_id,
        document_ids=document_ids,
        filename_by_id=filename_by_id,
    )
    receiving = apply_receiving_rules(match["match_run_id"])
    export_meta = None
    if create_export:
        export_meta = build_export_bundle(
            receiving["receiving_run_id"],
            pdf_total=len(document_ids),
            ocr_success=None,
            ocr_failed=None,
        )

    exceptions, csv_skipped = build_exceptions_from_live_state(
        match=match,
        receiving=receiving,
        document_ids=list(document_ids),
        filename_by_id=dict(filename_by_id),
    )
    document_stats, ocr_box_total = _document_stats(
        match=match,
        document_ids=list(document_ids),
        filename_by_id=dict(filename_by_id),
    )
    summary = _build_summary(
        match=match,
        receiving=receiving,
        exceptions=exceptions,
        csv_skipped=csv_skipped,
        ocr_box_total=ocr_box_total,
    )

    order_filename = None
    try:
        order_filename = get_order_workbook(order_id).get("filename")
    except (FileNotFoundError, ValueError, OSError):
        order_filename = None

    payload = {
        "pipeline_id": str(uuid.uuid4()),
        "created_at": _now(),
        "updated_at": _now(),
        "exceptions_synced_at": _now(),
        "order_id": order_id,
        "order_filename": order_filename,
        "document_ids": list(document_ids),
        "filename_by_id": dict(filename_by_id),
        "match_run_id": match["match_run_id"],
        "receiving_run_id": receiving["receiving_run_id"],
        "export_id": (export_meta or {}).get("export_id"),
        "summary": summary,
        "document_stats": document_stats,
        "csv_skipped": csv_skipped,
        "exceptions": exceptions,
        "match": match,
        "receiving": receiving,
        "export": export_meta,
    }
    return _write_pipeline(payload)
