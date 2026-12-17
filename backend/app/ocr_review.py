from __future__ import annotations

import json
import time
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any, Literal

from .ocr_batch import find_latest_successful_run, get_document_status, supplier_candidate_from_filename
from .ocr_product_validation import validate_product_row
from .ocr_structure import structure_stored_ocr_page
from .product_field_memory import apply_memory_to_fields, upsert_field_memory


BackendPath = Path(__file__).resolve().parents[1]
OCRReviewsPath = BackendPath / "storage" / "results" / "ocr-reviews"
OCRReviewsPath.mkdir(parents=True, exist_ok=True)

UserRowStatus = Literal["unreviewed", "edited", "confirmed"]
SupplierReviewStatus = Literal["uncertain", "confirmed"]
RowType = Literal["sale", "return", "exchange", "unknown"]
FIELD_NAMES = ("product_name", "color", "size", "quantity")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _review_path(document_id: str) -> Path:
    return OCRReviewsPath / f"{document_id}.json"


def load_review(document_id: str) -> dict[str, Any] | None:
    path = _review_path(document_id)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def save_review(review: dict[str, Any]) -> dict[str, Any]:
    document_id = review["document_id"]
    path = _review_path(document_id)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return review


def _empty_review(
    *,
    document_id: str,
    filename: str | None,
    run_id: str | None,
    dpi: int,
    source: str,
    page: int,
) -> dict[str, Any]:
    supplier_name = None
    if filename:
        supplier_name = supplier_candidate_from_filename(filename)["supplier_display_name"]
    status = get_document_status(document_id) or {}
    if isinstance(status.get("supplier_display_name"), str):
        supplier_name = status["supplier_display_name"]
    return {
        "document_id": document_id,
        "filename": filename,
        "run_id": run_id,
        "dpi": dpi,
        "source": source,
        "page": page,
        "supplier": {
            "value": supplier_name,
            "status": "uncertain",
            "origin": "filename_candidate",
            "updated_at": None,
        },
        "rows": {},
        "updated_at": _now(),
    }


def _field_payload(value: Any, *, origin: str = "reviewer") -> dict[str, Any]:
    if value is None or value == "":
        return {
            "value": None,
            "status": "missing",
            "evidence": [],
            "reasons": ["entered_by_reviewer_as_empty"],
            "origin": origin,
        }
    if isinstance(value, bool):
        raise ValueError("필드 값이 올바르지 않습니다.")
    return {
        "value": value,
        "status": "extracted",
        "evidence": [],
        "reasons": [],
        "origin": origin,
    }


def _normalize_quantity(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("수량은 정수여야 합니다.")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    number = int(text)
    return number


def ensure_base_structure(
    *,
    document_id: str,
    filename: str | None,
    dpi: int = 200,
    source: str = "rendered",
    page_number: int = 1,
) -> dict[str, Any]:
    success = find_latest_successful_run(document_id, dpi=dpi, source=source)  # type: ignore[arg-type]
    if success is None or not success.get("run_id"):
        raise FileNotFoundError("이 문서의 성공한 OCR 결과가 없습니다.")
    return structure_stored_ocr_page(
        run_id=str(success["run_id"]),
        document_id=document_id,
        page_number=page_number,
        dpi=dpi,  # type: ignore[arg-type]
        source=source,  # type: ignore[arg-type]
        filename=filename,
    )


def merge_review_view(
    *,
    document_id: str,
    filename: str | None,
    dpi: int = 200,
    source: str = "rendered",
    page_number: int = 1,
) -> dict[str, Any]:
    structured = ensure_base_structure(
        document_id=document_id,
        filename=filename,
        dpi=dpi,
        source=source,
        page_number=page_number,
    )
    review = load_review(document_id) or _empty_review(
        document_id=document_id,
        filename=filename or structured.get("filename"),
        run_id=structured.get("run_id"),
        dpi=dpi,
        source=source,
        page=page_number,
    )
    if review.get("run_id") != structured.get("run_id"):
        review["run_id"] = structured.get("run_id")
        review["dpi"] = dpi
        review["source"] = source
        review["page"] = page_number

    supplier = deepcopy(review.get("supplier") or {})
    structured_supplier_status = structured.get("supplier_status") or "uncertain"
    structured_supplier_name = structured.get("supplier_display_name")
    # Reviewer override wins; otherwise filename auto-id from structure is enough.
    if supplier.get("status") == "confirmed" and supplier.get("value"):
        supplier_confirmed = True
        supplier_display = supplier.get("value")
        supplier_status = "confirmed"
        supplier_origin = supplier.get("origin") or "reviewer"
    elif structured_supplier_status == "confirmed" and structured_supplier_name:
        supplier_confirmed = True
        supplier_display = structured_supplier_name
        supplier_status = "confirmed"
        supplier_origin = structured.get("supplier_origin") or "filename"
    else:
        supplier_confirmed = False
        supplier_display = supplier.get("value") or structured_supplier_name
        supplier_status = "uncertain"
        supplier_origin = supplier.get("origin") or structured.get("supplier_origin")

    reviewed_rows = review.get("rows") or {}
    merged_rows: list[dict[str, Any]] = []

    for row in structured["rows"]:
        merged = deepcopy(row)
        row_id = row["row_id"]
        overlay = reviewed_rows.get(row_id) or {}
        user_status: UserRowStatus = overlay.get("user_status") or "unreviewed"

        # Reviewer overlays:
        # - confirmed: operator signed off → trust overlay fully
        # - edited: apply values, but keep structured extracted fields when overlay left them empty
        # - unreviewed: ignore stale stubs so printed extraction improvements stay visible
        if user_status == "confirmed" and overlay.get("fields"):
            fields = deepcopy(merged.get("fields") or {})
            for field_name, field_data in overlay["fields"].items():
                if isinstance(field_data, Mapping):
                    fields[field_name] = deepcopy(field_data)
            merged["fields"] = fields
        elif user_status == "edited" and overlay.get("fields"):
            fields = deepcopy(merged.get("fields") or {})
            for field_name, field_data in overlay["fields"].items():
                if not isinstance(field_data, Mapping):
                    continue
                overlay_value = field_data.get("value")
                structured_field = (
                    fields.get(field_name) if isinstance(fields.get(field_name), Mapping) else None
                )
                if (
                    (overlay_value is None or overlay_value == "")
                    and structured_field
                    and structured_field.get("status") == "extracted"
                    and structured_field.get("value") not in (None, "")
                ):
                    continue
                fields[field_name] = deepcopy(field_data)
            merged["fields"] = fields
        if user_status == "confirmed" and overlay.get("row_type") in {
            "sale",
            "return",
            "exchange",
            "unknown",
        }:
            merged["row_type"] = overlay["row_type"]
        elif (
            user_status == "edited"
            and overlay.get("row_type") in {"sale", "return", "exchange"}
        ):
            merged["row_type"] = overlay["row_type"]
        # edited + unknown keeps structured sale/return/exchange classification

        if user_status == "unreviewed" and merged.get("row_candidate_status") == "candidate":
            fields = merged.get("fields") if isinstance(merged.get("fields"), Mapping) else None
            product_name = None
            if isinstance(fields, Mapping):
                product_name = (fields.get("product_name") or {}).get("value")
            filled, next_row_type, applied = apply_memory_to_fields(
                fields=dict(fields) if isinstance(fields, Mapping) else None,
                supplier=supplier_display,
                product_name=product_name,
                row_type=merged.get("row_type"),
            )
            if applied:
                merged["fields"] = filled
                if next_row_type:
                    merged["row_type"] = next_row_type
                merged["memory_applied_fields"] = applied

        validation = validate_product_row(
            fields=merged.get("fields"),
            row_candidate_status=merged.get("row_candidate_status"),
            is_product_row_candidate=merged.get("is_product_row_candidate"),
            supplier_confirmed=supplier_confirmed,
            source_verified=user_status in {"edited", "confirmed"},
            size_not_applicable=True,
            existing_review_reasons=merged.get("review_reasons") or [],
        )
        row_type = merged.get("row_type") or "unknown"
        auto_ok = bool(validation["auto_confirmable"]) and row_type in {"sale", "return", "exchange"}
        merged["decision"] = "auto_confirmable" if auto_ok else (
            "blocked" if validation["decision"] == "blocked" else "review_required"
        )
        merged["auto_confirmable"] = auto_ok
        merged["required_field_issues"] = validation["required_field_issues"]
        merged["review_required"] = (not auto_ok) and user_status != "confirmed" and validation["decision"] != "blocked"
        if validation["decision"] == "blocked":
            merged["review_required"] = True
        reasons = list(validation["review_reasons"])
        if row_type == "unknown":
            reasons.append("row_type_unknown_blocks_auto")
            merged["review_required"] = user_status != "confirmed"
        merged["review_reasons"] = list(dict.fromkeys(reasons))
        merged["user_status"] = user_status
        merged["edited"] = user_status in {"edited", "confirmed"}
        # Workflow "confirmed" includes automatic acceptance for receiving.
        merged["confirmed"] = user_status == "confirmed" or (auto_ok and user_status == "unreviewed")
        merged["auto_accepted"] = bool(auto_ok and user_status == "unreviewed")
        if "circled_receive" in overlay:
            merged["circled_receive"] = overlay.get("circled_receive")
        else:
            merged["circled_receive"] = None
        if user_status == "confirmed":
            merged["decision"] = "review_required" if validation["decision"] == "blocked" else "auto_confirmable"
            if validation["decision"] != "blocked":
                merged["review_required"] = False
                merged["decision"] = "auto_confirmable"
                merged["confirmed"] = True
        merged_rows.append(merged)

    product_rows = [row for row in merged_rows if row.get("row_candidate_status") == "candidate"]
    confirmed_count = sum(1 for row in product_rows if row.get("confirmed"))
    edited_count = sum(1 for row in product_rows if row.get("edited") and not row.get("confirmed"))
    pending_count = sum(1 for row in product_rows if row.get("review_required"))
    auto_accepted_count = sum(1 for row in product_rows if row.get("auto_accepted"))

    page_blob = " ".join(
        str(text)
        for row in structured.get("rows") or []
        for text in (row.get("raw_texts") or [row.get("combined_text") or ""])
    )
    page_compact = page_blob.replace(" ", "")
    red_pen_mode = "빨간펜" in page_compact or "빨간 펜" in page_blob
    kamjangkong_doc = "깜장콩" in str(supplier_display or "")

    return {
        **structured,
        "supplier_display_name": supplier_display,
        "supplier_status": supplier_status,
        "supplier_review_required": not supplier_confirmed,
        "supplier_origin": supplier_origin,
        "kamjangkong_red_pen_mode": bool(red_pen_mode or kamjangkong_doc),
        "rows": merged_rows,
        "review": {
            "document_id": document_id,
            "updated_at": review.get("updated_at"),
            "has_saved_review": _review_path(document_id).is_file(),
        },
        "product_row_candidate_count": len(product_rows),
        "auto_confirmable_row_count": sum(1 for row in merged_rows if row.get("auto_confirmable")),
        "auto_accepted_row_count": auto_accepted_count,
        "review_required_row_count": sum(1 for row in merged_rows if row.get("review_required")),
        "blocked_row_count": sum(1 for row in merged_rows if row.get("decision") == "blocked"),
        "sale_row_count": sum(1 for row in product_rows if row.get("row_type") == "sale"),
        "return_row_count": sum(1 for row in product_rows if row.get("row_type") == "return"),
        "exchange_row_count": sum(1 for row in product_rows if row.get("row_type") == "exchange"),
        "unknown_row_type_count": sum(1 for row in product_rows if row.get("row_type") == "unknown"),
        "confirmed_row_count": confirmed_count,
        "edited_row_count": edited_count,
        "pending_row_count": pending_count,
    }


def confirm_supplier(
    *,
    document_id: str,
    filename: str | None,
    supplier_name: str,
    dpi: int = 200,
    source: str = "rendered",
    page_number: int = 1,
) -> dict[str, Any]:
    name = supplier_name.strip()
    if not name:
        raise ValueError("거래처명을 입력해 주세요.")
    review = load_review(document_id) or _empty_review(
        document_id=document_id,
        filename=filename,
        run_id=None,
        dpi=dpi,
        source=source,
        page=page_number,
    )
    review["filename"] = filename or review.get("filename")
    review["supplier"] = {
        "value": name,
        "status": "confirmed",
        "origin": "reviewer",
        "updated_at": _now(),
    }
    review["updated_at"] = _now()
    save_review(review)
    return merge_review_view(
        document_id=document_id,
        filename=filename,
        dpi=dpi,
        source=source,
        page_number=page_number,
    )


def batch_confirm_supplier(
    *,
    document_ids: list[str],
    supplier_name: str,
    filename_by_id: dict[str, str | None],
    dpi: int = 200,
    source: str = "rendered",
) -> dict[str, Any]:
    results = []
    for document_id in document_ids:
        view = confirm_supplier(
            document_id=document_id,
            filename=filename_by_id.get(document_id),
            supplier_name=supplier_name,
            dpi=dpi,
            source=source,
        )
        results.append(
            {
                "document_id": document_id,
                "supplier_display_name": view["supplier_display_name"],
                "supplier_status": view["supplier_status"],
                "confirmed_row_count": view["confirmed_row_count"],
                "pending_row_count": view["pending_row_count"],
            }
        )
    return {
        "supplier_name": supplier_name.strip(),
        "count": len(results),
        "documents": results,
    }


def save_row_review(
    *,
    document_id: str,
    filename: str | None,
    row_id: str,
    fields: dict[str, Any],
    row_type: RowType,
    confirm: bool = False,
    dpi: int = 200,
    source: str = "rendered",
    page_number: int = 1,
    circled_receive: bool | None = None,
) -> dict[str, Any]:
    view = merge_review_view(
        document_id=document_id,
        filename=filename,
        dpi=dpi,
        source=source,
        page_number=page_number,
    )
    target = next((row for row in view["rows"] if row["row_id"] == row_id), None)
    if target is None:
        raise FileNotFoundError("상품 행을 찾을 수 없습니다.")
    if target.get("row_candidate_status") != "candidate":
        raise ValueError("상품 후보 행만 수정할 수 있습니다.")

    quantity = _normalize_quantity(fields.get("quantity"))
    normalized_fields = {
        "product_name": _field_payload(fields.get("product_name")),
        "color": _field_payload(fields.get("color")),
        "size": _field_payload(fields.get("size")),
        "quantity": _field_payload(quantity),
    }
    review = load_review(document_id) or _empty_review(
        document_id=document_id,
        filename=filename or view.get("filename"),
        run_id=view.get("run_id"),
        dpi=dpi,
        source=source,
        page=page_number,
    )
    review["filename"] = filename or view.get("filename")
    review["run_id"] = view.get("run_id")
    rows = dict(review.get("rows") or {})
    previous = dict(rows.get(row_id) or {})
    circled_value = (
        circled_receive
        if circled_receive is not None
        else previous.get("circled_receive")
    )
    rows[row_id] = {
        "fields": normalized_fields,
        "row_type": row_type,
        "user_status": "edited",
        "updated_at": _now(),
        "circled_receive": circled_value,
    }
    review["rows"] = rows
    review["updated_at"] = _now()
    save_review(review)

    merged = merge_review_view(
        document_id=document_id,
        filename=filename,
        dpi=dpi,
        source=source,
        page_number=page_number,
    )
    if confirm:
        current = next(row for row in merged["rows"] if row["row_id"] == row_id)
        if (
            current.get("decision") == "blocked"
            or merged.get("supplier_status") != "confirmed"
            or current.get("required_field_issues")
        ):
            raise ValueError(
                "거래처 확정과 필수 필드가 완료된 행만 확정할 수 있습니다."
            )
        rows[row_id]["user_status"] = "confirmed"
        rows[row_id]["updated_at"] = _now()
        review["rows"] = rows
        review["updated_at"] = _now()
        save_review(review)
        # Permanent learning only after explicit confirm.
        upsert_field_memory(
            supplier=view.get("supplier_display_name"),
            product_name=normalized_fields["product_name"].get("value"),
            color=normalized_fields["color"].get("value"),
            size=normalized_fields["size"].get("value"),
            quantity=normalized_fields["quantity"].get("value"),
            row_type=row_type,
        )
        merged = merge_review_view(
            document_id=document_id,
            filename=filename,
            dpi=dpi,
            source=source,
            page_number=page_number,
        )
    return merged


def confirm_rows_for_document(
    *,
    document_id: str,
    filename: str | None,
    row_ids: list[str] | None = None,
    dpi: int = 200,
    source: str = "rendered",
    page_number: int = 1,
) -> dict[str, Any]:
    view = merge_review_view(
        document_id=document_id,
        filename=filename,
        dpi=dpi,
        source=source,
        page_number=page_number,
    )
    if view.get("supplier_status") != "confirmed":
        raise ValueError("거래처를 먼저 확정해 주세요.")

    review = load_review(document_id) or _empty_review(
        document_id=document_id,
        filename=filename or view.get("filename"),
        run_id=view.get("run_id"),
        dpi=dpi,
        source=source,
        page=page_number,
    )
    rows = dict(review.get("rows") or {})
    targets = row_ids or [
        row["row_id"]
        for row in view["rows"]
        if row.get("row_candidate_status") == "candidate"
    ]
    confirmed = 0
    skipped = 0
    for row in view["rows"]:
        if row["row_id"] not in targets:
            continue
        if row.get("row_candidate_status") != "candidate":
            skipped += 1
            continue
        # Re-validate with current overlay assuming edited/verified.
        fields = row.get("fields")
        validation = validate_product_row(
            fields=fields,
            row_candidate_status=row.get("row_candidate_status"),
            is_product_row_candidate=row.get("is_product_row_candidate"),
            supplier_confirmed=True,
            source_verified=True,
            existing_review_reasons=row.get("review_reasons") or [],
        )
        if validation["decision"] == "blocked" or validation["required_field_issues"]:
            skipped += 1
            continue
        existing = dict(rows.get(row["row_id"]) or {})
        if existing.get("fields"):
            existing_fields = existing["fields"]
        else:
            existing_fields = {}
            for name in FIELD_NAMES:
                source_field = (fields or {}).get(name) if isinstance(fields, dict) else None
                value = source_field.get("value") if isinstance(source_field, dict) else None
                if name == "quantity":
                    value = _normalize_quantity(value)
                existing_fields[name] = _field_payload(value)
        rows[row["row_id"]] = {
            "fields": existing_fields,
            "row_type": existing.get("row_type") or row.get("row_type") or "unknown",
            "user_status": "confirmed",
            "updated_at": _now(),
        }
        confirmed += 1
    review["rows"] = rows
    review["updated_at"] = _now()
    save_review(review)
    merged = merge_review_view(
        document_id=document_id,
        filename=filename,
        dpi=dpi,
        source=source,
        page_number=page_number,
    )
    merged["batch_confirm_summary"] = {"confirmed": confirmed, "skipped": skipped}
    return merged


def list_review_summaries(
    *,
    filename_by_id: dict[str, str],
    dpi: int = 200,
    source: str = "rendered",
) -> list[dict[str, Any]]:
    summaries = []
    for document_id, filename in filename_by_id.items():
        try:
            view = merge_review_view(
                document_id=document_id,
                filename=filename,
                dpi=dpi,
                source=source,
            )
        except FileNotFoundError:
            continue
        summaries.append(
            {
                "document_id": document_id,
                "filename": filename,
                "supplier_display_name": view.get("supplier_display_name"),
                "supplier_status": view.get("supplier_status"),
                "product_row_candidate_count": view.get("product_row_candidate_count"),
                "confirmed_row_count": view.get("confirmed_row_count"),
                "pending_row_count": view.get("pending_row_count"),
                "review_required_row_count": view.get("review_required_row_count"),
                "updated_at": (view.get("review") or {}).get("updated_at"),
            }
        )
    return summaries
