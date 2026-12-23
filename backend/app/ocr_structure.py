from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from .ocr import OCRDPI, OCRSource, get_ocr_page
from .ocr_batch import get_document_status, supplier_candidate_from_filename
from .ocr_product_parser import _money_amount, parse_product_row_candidate
from .ocr_product_rows import generate_product_row_candidates
from .ocr_product_validation import validate_product_row
from .ocr_row_type import classify_row_type
from .option_match_memory import lookup_option_rule
from .order_excel import list_order_workbooks
from .supplier_alias import suppliers_equivalent

# Full phrase only — bare 「미송분」+「발송」칸이 페이지에 따로 있어도 결합하지 않음.
_PAGE_MISONG_ARRIVED_RE = re.compile(r"미송분\s*발송")
# 크레파스 등: 「미송분」이 「미송문」으로, 「발송」이 「발」로 갈라져 읽힘.
_PAGE_MISONG_GARBLED_RE = re.compile(r"미송[분문]\s*발")
_MISONG_LABEL_RE = re.compile(r"^미송[분문]$")
_SHIP_LABEL_RE = re.compile(r"^발송?$")
_PIECE_COUNT_RE = re.compile(r"^(\d{1,3})\s*건$")


def _item_box(item: dict[str, Any]) -> list[float] | None:
    box = item.get("bbox")
    if isinstance(box, (list, tuple)) and len(box) >= 4:
        try:
            return [float(box[0]), float(box[1]), float(box[2]), float(box[3])]
        except (TypeError, ValueError):
            return None
    return None


def _same_band(a: list[float], b: list[float]) -> bool:
    return not (a[3] < b[1] or b[3] < a[1])


def _page_misong_arrived_markers(
    page_data: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> list[str]:
    """Detect document-level 「미송분 발송」 headers (라원 등) for all product rows.

    Match inside a single OCR box / band only. Joining the whole page would
    false-positive on forms that have separate 「미송분」 and 「발송」 columns
    (버튼 ※ 미송 전표).
    """
    parts: list[str] = []
    for item in page_data.get("items") or []:
        parts.append(str(item.get("text") or ""))
    for candidate in candidates:
        parts.append(str(candidate.get("combined_text") or ""))
        for raw in candidate.get("raw_texts") or []:
            parts.append(str(raw))
    for text in parts:
        if not text:
            continue
        if _PAGE_MISONG_ARRIVED_RE.search(text) or _PAGE_MISONG_GARBLED_RE.search(text):
            return ["미송분 발송"]
        compact = re.sub(r"\s+", "", text)
        if "미송분발송" in compact or "미송문발송" in compact or "미송문발" in compact:
            return ["미송분 발송"]

    # Split header boxes on the same line: 「미송문」 next to 「발」.
    boxed: list[tuple[str, list[float]]] = []
    for item in page_data.get("items") or []:
        text = re.sub(r"\s+", "", str(item.get("text") or ""))
        box = _item_box(item)
        if text and box:
            boxed.append((text, box))
    labels = [(text, box) for text, box in boxed if _MISONG_LABEL_RE.fullmatch(text)]
    ships = [(text, box) for text, box in boxed if _SHIP_LABEL_RE.fullmatch(text)]
    for _label, label_box in labels:
        for _ship, ship_box in ships:
            if not _same_band(label_box, ship_box):
                continue
            gap = ship_box[0] - label_box[2]
            if -12 <= gap <= 28:
                return ["미송분 발송"]
    return []


def _page_piece_summary(page_data: dict[str, Any]) -> tuple[int, int] | None:
    """Read slip footer 「1건」 and the amount on that same line."""
    items = list(page_data.get("items") or [])
    counts: list[tuple[int, list[float] | None]] = []
    for item in items:
        text = re.sub(r"\s+", "", str(item.get("text") or ""))
        match = _PIECE_COUNT_RE.fullmatch(text)
        if match:
            counts.append((int(match.group(1)), _item_box(item)))
    if len(counts) != 1:
        return None
    count, count_box = counts[0]
    if count < 1:
        return None
    amounts: list[int] = []
    for item in items:
        amount = _money_amount(str(item.get("text") or ""))
        if amount is None:
            continue
        box = _item_box(item)
        if count_box and box and not _same_band(count_box, box):
            continue
        if count_box and box and box[0] + 8 < count_box[0]:
            continue
        amounts.append(amount)
    if len(amounts) != 1:
        return None
    return count, amounts[0]


def _row_unit_amount(row: dict[str, Any]) -> int | None:
    amounts: list[int] = []
    for text in row.get("raw_texts") or []:
        amount = _money_amount(str(text))
        if amount is not None:
            amounts.append(amount)
    if len(amounts) == 1:
        return amounts[0]
    return None


def _recover_missing_quantities(
    rows: list[dict[str, Any]],
    page_data: dict[str, Any],
) -> None:
    """Fill a missing qty only when the slip footer count and amount prove it.

    크레파스: 수량 칸이 OCR에서 빠지고 단가 11,000 · 소계 1건 11,000이면 수량 1.
    """
    summary = _page_piece_summary(page_data)
    if summary is None:
        return
    count, amount = summary
    products = [
        row
        for row in rows
        if row.get("row_candidate_status") == "candidate" and isinstance(row.get("fields"), dict)
    ]
    missing = [
        row
        for row in products
        if ((row.get("fields") or {}).get("quantity") or {}).get("value") is None
    ]
    if not missing:
        return

    def _set_qty(row: dict[str, Any], qty: int, reason: str) -> None:
        fields = dict(row.get("fields") or {})
        quantity = dict(fields.get("quantity") or {})
        quantity["value"] = qty
        quantity["status"] = "extracted"
        quantity["reasons"] = list(dict.fromkeys(list(quantity.get("reasons") or []) + [reason]))
        fields["quantity"] = quantity
        row["fields"] = fields

    if len(products) == 1 and len(missing) == 1:
        unit = _row_unit_amount(missing[0])
        if unit and count * unit == amount:
            _set_qty(missing[0], count, "quantity_inferred_from_slip_piece_count")
        return

    if len(missing) != len(products) or len(products) != count:
        return
    units: list[int] = []
    for row in products:
        unit = _row_unit_amount(row)
        if unit is None:
            return
        units.append(unit)
    if sum(units) != amount:
        return
    for row in products:
        _set_qty(row, 1, "quantity_inferred_from_slip_piece_count")


BackendPath = Path(__file__).resolve().parents[1]
OCRStructuresPath = BackendPath / "storage" / "results" / "ocr-structures"
OCRStructuresPath.mkdir(parents=True, exist_ok=True)


def structure_ocr_page_data(
    page_data: dict[str, Any],
    *,
    run_id: str,
    document_id: str,
    page_number: int,
    dpi: OCRDPI,
    source: OCRSource,
    filename: str | None = None,
    supplier_display_name: str | None = None,
    supplier_status: str = "uncertain",
) -> dict[str, Any]:
    """Build structured product rows from an OCR page without mutating it."""
    resolved_filename = filename or (
        page_data["filename"] if isinstance(page_data.get("filename"), str) else None
    )
    supplier_origin = None
    if supplier_display_name is None:
        status = get_document_status(document_id) or {}
        if resolved_filename:
            candidate = supplier_candidate_from_filename(resolved_filename)
            supplier_display_name = candidate["supplier_display_name"]
            supplier_status = candidate["supplier_status"]
            supplier_origin = candidate.get("supplier_origin")
        elif isinstance(status.get("supplier_display_name"), str):
            supplier_display_name = status["supplier_display_name"]
            supplier_status = str(status.get("supplier_status") or "uncertain")
            supplier_origin = status.get("supplier_origin")

    supplier_confirmed = supplier_status == "confirmed"
    candidates = generate_product_row_candidates(page_data)
    page_arrived_markers = _page_misong_arrived_markers(page_data, candidates)
    order_option_rows = _order_rows_for_supplier(supplier_display_name)
    analyzed_rows: list[dict[str, Any]] = []

    for candidate in candidates:
        row = dict(candidate)
        row["linked_band_row_ids"] = list(candidate.get("linked_band_row_ids") or [])
        row["band_link_evidence"] = list(candidate.get("band_link_evidence") or [])
        row["extraction_confidence"] = candidate.get("extraction_confidence") or "low"
        if candidate["is_product_row_candidate"] is True:
            parsed = parse_product_row_candidate(
                candidate,
                order_option_rows=order_option_rows,
            )
            # Apply user-confirmed color mapping after structural split (matching only).
            fields = parsed.get("fields") or {}
            product_name = (fields.get("product_name") or {}).get("value")
            color_value = (fields.get("color") or {}).get("value")
            if supplier_display_name and product_name and color_value:
                rule = lookup_option_rule(
                    supplier=supplier_display_name,
                    product_name=str(product_name),
                    kind="color",
                    janggi_value=str(color_value),
                )
                if rule and rule.get("order_value"):
                    color_field = dict(fields.get("color") or {})
                    color_field["value"] = rule["order_value"]
                    color_field["status"] = "extracted"
                    color_field["reasons"] = list(
                        dict.fromkeys(
                            list(color_field.get("reasons") or [])
                            + ["applied_remembered_color_rule"]
                        )
                    )
                    fields["color"] = color_field
                    parsed["fields"] = fields
                    split = dict(parsed.get("option_split") or {})
                    split["remembered_color_rule"] = rule.get("order_value")
                    parsed["option_split"] = split
            row["field_parse_status"] = "parsed"
            row["field_parse_skip_reason"] = None
            row["fields"] = parsed["fields"]
            row["option_split"] = parsed.get("option_split")
            markers = list(parsed.get("misong_markers") or [])
            for marker in page_arrived_markers:
                if marker not in markers:
                    markers.append(marker)
            row["misong_markers"] = markers
            row["unassigned_option_tokens"] = list(
                parsed.get("unassigned_option_tokens") or []
            )
            merged_reasons = list(
                dict.fromkeys(candidate["review_reasons"] + parsed["review_reasons"])
            )
        else:
            row["field_parse_status"] = "skipped"
            row["field_parse_skip_reason"] = (
                "row_not_classified_as_product_candidate"
            )
            row["fields"] = None
            merged_reasons = list(
                dict.fromkeys(
                    candidate["review_reasons"]
                    + ["field_parse_skipped_for_non_product_or_uncertain_row"]
                )
            )

        row_type = classify_row_type(
            combined_text=str(candidate.get("combined_text") or ""),
            fields=row["fields"],
            raw_texts=candidate.get("raw_texts") or [],
        )
        row["row_type"] = row_type["row_type"]
        row["row_type_confidence"] = row_type["row_type_confidence"]
        merged_reasons = list(dict.fromkeys(merged_reasons + row_type["reasons"]))

        validation = validate_product_row(
            fields=row["fields"],
            row_candidate_status=candidate["row_candidate_status"],
            is_product_row_candidate=candidate["is_product_row_candidate"],
            supplier_confirmed=supplier_confirmed,
            source_verified=False,
            # Size often absent on free-size goods; color+qty gate auto path.
            size_not_applicable=True,
            existing_review_reasons=merged_reasons,
        )
        row["decision"] = validation["decision"]
        row["auto_confirmable"] = validation["auto_confirmable"]
        row["required_field_issues"] = validation["required_field_issues"]
        # Row-type uncertainty (unknown) still forces review; sale/return/exchange do not.
        if row_type["review_required"] or row_type["row_type"] == "unknown":
            row["auto_confirmable"] = False
            if row["decision"] == "auto_confirmable":
                row["decision"] = "review_required"
            row["review_required"] = True
            row["review_reasons"] = list(
                dict.fromkeys(validation["review_reasons"] + row_type["reasons"] + ["row_type_unknown_blocks_auto"])
            )
        else:
            row["review_required"] = validation["review_required"]
            row["review_reasons"] = validation["review_reasons"]
        analyzed_rows.append(row)

    _recover_missing_quantities(analyzed_rows, page_data)
    for row in analyzed_rows:
        if row.get("row_candidate_status") != "candidate":
            continue
        quantity = ((row.get("fields") or {}).get("quantity") or {})
        if "quantity_inferred_from_slip_piece_count" not in (quantity.get("reasons") or []):
            continue
        row_type = classify_row_type(
            combined_text=str(row.get("combined_text") or ""),
            fields=row.get("fields"),
            raw_texts=row.get("raw_texts") or [],
        )
        row["row_type"] = row_type["row_type"]
        row["row_type_confidence"] = row_type["row_type_confidence"]
        validation = validate_product_row(
            fields=row.get("fields"),
            row_candidate_status=row["row_candidate_status"],
            is_product_row_candidate=row.get("is_product_row_candidate"),
            supplier_confirmed=supplier_confirmed,
            source_verified=False,
            size_not_applicable=True,
            existing_review_reasons=list(row.get("review_reasons") or []),
        )
        row["decision"] = validation["decision"]
        row["auto_confirmable"] = validation["auto_confirmable"]
        row["required_field_issues"] = validation["required_field_issues"]
        if row_type["review_required"] or row_type["row_type"] == "unknown":
            row["auto_confirmable"] = False
            row["decision"] = "review_required"
            row["review_required"] = True
            row["review_reasons"] = list(
                dict.fromkeys(
                    validation["review_reasons"]
                    + row_type["reasons"]
                    + ["row_type_unknown_blocks_auto"]
                )
            )
        else:
            row["review_required"] = validation["review_required"]
            row["review_reasons"] = validation["review_reasons"]

    product_rows = [
        row for row in analyzed_rows if row["row_candidate_status"] == "candidate"
    ]
    return {
        "run_id": run_id,
        "document_id": document_id,
        "filename": resolved_filename,
        "supplier_display_name": supplier_display_name,
        "supplier_status": supplier_status,
        "supplier_origin": supplier_origin,
        "supplier_review_required": supplier_status != "confirmed",
        "page": page_number,
        "dpi": dpi,
        "source": source,
        "image_width": (
            page_data["image_width"]
            if isinstance(page_data.get("image_width"), int)
            else None
        ),
        "image_height": (
            page_data["image_height"]
            if isinstance(page_data.get("image_height"), int)
            else None
        ),
        "total_row_count": len(analyzed_rows),
        "product_row_candidate_count": sum(
            row["row_candidate_status"] == "candidate" for row in analyzed_rows
        ),
        "non_product_row_count": sum(
            row["row_candidate_status"] == "non_product" for row in analyzed_rows
        ),
        "uncertain_row_count": sum(
            row["row_candidate_status"] == "uncertain" for row in analyzed_rows
        ),
        "auto_confirmable_row_count": sum(
            row["auto_confirmable"] for row in analyzed_rows
        ),
        "review_required_row_count": sum(
            row["decision"] == "review_required" for row in analyzed_rows
        ),
        "blocked_row_count": sum(row["decision"] == "blocked" for row in analyzed_rows),
        "sale_row_count": sum(row.get("row_type") == "sale" for row in product_rows),
        "return_row_count": sum(row.get("row_type") == "return" for row in product_rows),
        "exchange_row_count": sum(
            row.get("row_type") == "exchange" for row in product_rows
        ),
        "unknown_row_type_count": sum(
            row.get("row_type") == "unknown" for row in product_rows
        ),
        "rows": analyzed_rows,
    }


def _order_rows_for_supplier(supplier_display_name: str | None) -> list[dict[str, Any]]:
    """Load order-excel rows for this supplier only (read-only; never invent options)."""
    if not supplier_display_name:
        return []
    try:
        workbooks = list_order_workbooks()
    except (OSError, ValueError, TypeError):
        return []
    if not workbooks:
        return []
    # Prefer the newest workbook that contains this supplier.
    rows: list[dict[str, Any]] = []
    for book in reversed(workbooks):
        try:
            from .order_excel import get_order_workbook

            order = get_order_workbook(str(book.get("order_id")))
        except (FileNotFoundError, ValueError, OSError):
            continue
        matched = [
            row
            for row in (order.get("rows") or [])
            if suppliers_equivalent(supplier_display_name, row.get("supplier"))
        ]
        if matched:
            rows = matched
            break
    return rows


def structure_stored_ocr_page(
    *,
    run_id: str,
    document_id: str,
    page_number: int,
    dpi: OCRDPI,
    source: OCRSource,
    filename: str | None = None,
) -> dict[str, Any]:
    stored = get_ocr_page(run_id, document_id, dpi, source, page_number)
    page_data = stored.get("result")
    if not isinstance(page_data, dict):
        raise ValueError("OCR 페이지 결과가 객체 형식이 아닙니다.")
    return structure_ocr_page_data(
        page_data,
        run_id=run_id,
        document_id=document_id,
        page_number=page_number,
        dpi=dpi,
        source=source,
        filename=filename,
    )


def save_structure_sidecar(structured: dict[str, Any]) -> dict[str, Any]:
    structure_id = str(uuid.uuid4())
    payload = {
        "structure_id": structure_id,
        "schema_version": "1.0",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        **structured,
    }
    directory = (
        OCRStructuresPath
        / structure_id
        / structured["document_id"]
        / structured["source"]
        / str(structured["dpi"])
    )
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"page-{int(structured['page']):04d}.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)

    index = {
        "structure_id": structure_id,
        "run_id": structured["run_id"],
        "document_id": structured["document_id"],
        "filename": structured.get("filename"),
        "supplier_display_name": structured.get("supplier_display_name"),
        "supplier_status": structured.get("supplier_status"),
        "page": structured["page"],
        "dpi": structured["dpi"],
        "source": structured["source"],
        "product_row_candidate_count": structured["product_row_candidate_count"],
        "review_required_row_count": structured["review_required_row_count"],
        "auto_confirmable_row_count": structured["auto_confirmable_row_count"],
        "blocked_row_count": structured["blocked_row_count"],
        "created_at": payload["created_at"],
        "result_path": str(path.relative_to(BackendPath)).replace("\\", "/"),
    }
    index_path = OCRStructuresPath / f"{structure_id}.json"
    temporary_index = index_path.with_suffix(".json.tmp")
    temporary_index.write_text(
        json.dumps(index, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary_index.replace(index_path)
    return payload


def list_structure_sidecars() -> list[dict[str, Any]]:
    records = []
    for path in sorted(OCRStructuresPath.glob("*.json")):
        records.append(json.loads(path.read_text(encoding="utf-8")))
    return sorted(records, key=lambda item: item.get("created_at", ""), reverse=True)


def get_structure_sidecar(structure_id: str) -> dict[str, Any]:
    index_path = OCRStructuresPath / f"{structure_id}.json"
    if not index_path.is_file():
        raise FileNotFoundError("구조화 결과를 찾을 수 없습니다.")
    index = json.loads(index_path.read_text(encoding="utf-8"))
    result_path = BackendPath / index["result_path"]
    if not result_path.is_file():
        raise FileNotFoundError("구조화 결과 파일이 없습니다.")
    return json.loads(result_path.read_text(encoding="utf-8"))
