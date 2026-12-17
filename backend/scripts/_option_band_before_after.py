"""Before/after metrics for name_price → trailing option_like absorb.

Does not mutate OCR originals or review overlays. Writes a comparison report only.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

from app.main import OriginalsPath, _pdf_info
from app.ocr_product_parser import parse_product_row_candidate
from app.ocr_product_rows import (
    _absorb_neighbors,
    _text_role,
    _vertically_adjacent,
    generate_product_row_candidates,
)
from app.ocr_structure import structure_ocr_page_data
from app.order_match import match_order_to_ocr
from app.ocr import get_ocr_page
from app.ocr_batch import find_latest_successful_run

TARGET = {
    "버튼.pdf",
    "루리.pdf",
    "핫플레이스.pdf",
    "아미.pdf",
    "재미주.pdf",
    "럭키룸.pdf",
    "키키.pdf",
    "깜장콩.pdf",
    "유돈노미.pdf",
    "모아모아.pdf",
    "블랙바나나.pdf",
    "이안.pdf",
    "아라.pdf",
    "플랫유.pdf",
    "바이율.pdf",
    "딸래미.pdf",
    "이레.pdf",
    "슬로그.pdf",
    "레오파드.pdf",
}

ORDER_ID = "ad4b1592-a512-4388-abe7-2d0e01472b19"
OUT = Path("storage/results/option-band-before-after.json")


def _link_before(candidates: list[dict[str, Any]]) -> None:
    """Pre-change behavior: self-contained name_price never absorbs trailing options."""
    from app.ocr_product_rows import _has_amount, _promote_to_candidate

    index = 0
    while index < len(candidates):
        primary = candidates[index]
        if not primary.get("source_item_ids"):
            index += 1
            continue
        if primary["row_candidate_status"] == "non_product" and _text_role(
            primary["combined_text"]
        ) == "summary":
            index += 1
            continue

        primary_role = _text_role(primary["combined_text"])
        if primary_role not in {"name_like", "name_option", "name_price"}:
            index += 1
            continue

        if primary_role == "name_price" and primary["row_candidate_status"] == "candidate":
            index += 1
            continue

        absorb_at: list[int] = []
        cursor = index + 1
        got_price = primary_role == "name_price"
        while cursor < len(candidates):
            neighbor = candidates[cursor]
            if not neighbor.get("source_item_ids"):
                break
            if not _vertically_adjacent(
                primary if not absorb_at else candidates[absorb_at[-1]], neighbor
            ):
                break
            neighbor_role = _text_role(neighbor["combined_text"])
            if neighbor_role in {"name_like", "name_option", "name_price"}:
                break
            if neighbor_role in {"price_like", "option_like"}:
                absorb_at.append(cursor)
                if neighbor_role == "price_like":
                    got_price = True
                    cursor += 1
                    break
                cursor += 1
                continue
            break

        if absorb_at and (got_price or primary_role in {"name_option", "name_like"}):
            linked = [candidates[i] for i in absorb_at]
            has_price = got_price or any(
                _text_role(row["combined_text"]) == "price_like" for row in linked
            )
            if has_price or primary_role == "name_option":
                _absorb_neighbors(primary, linked)

        if primary["row_candidate_status"] != "candidate":
            combined_role = _text_role(primary["combined_text"])
            if combined_role in {"name_price", "name_option"}:
                _promote_to_candidate(
                    primary,
                    extra_reasons=["adjacent_band_link_promoted"]
                    if primary.get("linked_band_row_ids")
                    else ["single_band_promoted_without_slash"],
                )
            elif combined_role == "name_like" and _has_amount(primary["combined_text"]):
                _promote_to_candidate(
                    primary,
                    extra_reasons=["single_band_promoted_without_slash"],
                )

        index += 1


def _docs() -> list[tuple[str, str]]:
    docs = []
    for path in sorted(OriginalsPath.glob("*__*.pdf")):
        info = _pdf_info(path)
        if info.filename in TARGET:
            docs.append((info.id, info.filename))
    return docs


def _load_page(document_id: str) -> tuple[str, dict[str, Any]]:
    success = find_latest_successful_run(document_id, dpi=200, source="rendered")
    if success is None or not success.get("run_id"):
        raise FileNotFoundError(document_id)
    run_id = str(success["run_id"])
    stored = get_ocr_page(run_id, document_id, 200, "rendered", 1)
    page = stored.get("result")
    if not isinstance(page, dict):
        raise ValueError(document_id)
    return run_id, page


def _analyze_page(
    *,
    document_id: str,
    filename: str,
    page: dict[str, Any],
    run_id: str,
) -> dict[str, Any]:
    structured = structure_ocr_page_data(
        page,
        run_id=run_id,
        document_id=document_id,
        page_number=1,
        dpi=200,
        source="rendered",
        filename=filename,
    )
    candidates = [
        row
        for row in structured["rows"]
        if row.get("row_candidate_status") == "candidate"
    ]

    option_linked = 0
    options_complete = 0
    name_corrupted = 0
    cross_product = 0
    details: list[dict[str, Any]] = []

    for row in candidates:
        fields = row.get("fields") or {}
        name = (fields.get("product_name") or {}).get("value")
        color = (fields.get("color") or {}).get("value")
        size = (fields.get("size") or {}).get("value")
        qty = (fields.get("quantity") or {}).get("value")
        evidence = row.get("band_link_evidence") or []
        option_absorbs = [
            e
            for e in evidence
            if e.get("reason") == "adjacent_option_or_price_band"
            and _text_role(str(e.get("absorbed_text") or "")) == "option_like"
        ]
        if option_absorbs:
            option_linked += 1
            for e in option_absorbs:
                absorbed = str(e.get("absorbed_text") or "")
                # Cross-product signal: absorbed band looks like a product title.
                if _text_role(absorbed) in {"name_like", "name_option", "name_price"}:
                    cross_product += 1
                head = absorbed.split("/", 1)[0].strip()
                from app.ocr_product_rows import _PRODUCT_NAME_HINT, _HANGUL
                import re

                if _PRODUCT_NAME_HINT.search(head) or (
                    len(_HANGUL.findall(head)) >= 6
                    and not re.search(
                        r"(블랙|화이트|베이지|그레이|브라운|핑크|네이비|아이보리|크림|레드|블루|카키|차콜|오트|다크)",
                        head,
                    )
                ):
                    cross_product += 1

        if color and size:
            options_complete += 1
        if isinstance(name, str) and any(ch.isdigit() for ch in name) and "," in name:
            # Money left inside product_name after absorb — corruption signal.
            if any(opt.get("absorbed_text") for opt in option_absorbs):
                name_corrupted += 1

        if option_absorbs or ("다크브라" in (row.get("combined_text") or "")):
            details.append(
                {
                    "filename": filename,
                    "text": (row.get("combined_text") or "")[:140],
                    "name": name,
                    "color": color,
                    "size": size,
                    "qty": qty,
                    "option_absorbs": [
                        e.get("absorbed_text") for e in option_absorbs
                    ],
                    "auto": bool(row.get("auto_confirmable")),
                    "decision": row.get("decision"),
                }
            )

    pending_like = sum(
        1
        for row in candidates
        if row.get("review_required") or not row.get("auto_confirmable")
    )
    auto = sum(1 for row in candidates if row.get("auto_confirmable"))

    # Orphan option_like bands still left as non-candidates after name_price.
    orphan_options = 0
    for row in structured["rows"]:
        if row.get("row_candidate_status") == "candidate":
            continue
        text = row.get("combined_text") or ""
        if not text:
            continue
        if _text_role(text) == "option_like" and "absorbed_into_adjacent_product_row" not in (
            row.get("review_reasons") or []
        ):
            orphan_options += 1

    return {
        "filename": filename,
        "candidates": len(candidates),
        "option_linked": option_linked,
        "options_complete": options_complete,
        "orphan_option_bands": orphan_options,
        "pending_or_review": pending_like,
        "auto_confirmable": auto,
        "name_corrupted": name_corrupted,
        "cross_product_merges": cross_product,
        "details": details,
    }


def _run_mode(link_fn: Callable[[list[dict[str, Any]]], None] | None) -> dict[str, Any]:
    docs = _docs()
    per_doc: list[dict[str, Any]] = []
    ctx = (
        patch(
            "app.ocr_product_rows._link_adjacent_product_parts",
            link_fn,
        )
        if link_fn is not None
        else nullcontext()
    )
    with ctx:
        for document_id, filename in docs:
            run_id, page = _load_page(document_id)
            per_doc.append(
                _analyze_page(
                    document_id=document_id,
                    filename=filename,
                    page=page,
                    run_id=run_id,
                )
            )

        filename_by_id = {d: f for d, f in docs}
        match = match_order_to_ocr(
            order_id=ORDER_ID,
            document_ids=[d for d, _ in docs],
            filename_by_id=filename_by_id,
        )

    totals = Counter()
    for row in per_doc:
        for key in (
            "candidates",
            "option_linked",
            "options_complete",
            "orphan_option_bands",
            "pending_or_review",
            "auto_confirmable",
            "name_corrupted",
            "cross_product_merges",
        ):
            totals[key] += int(row[key])

    summary = match.get("summary") or {}
    # Keep numeric counters only; tolerate schema drift across summary keys.
    interesting = [
        "ocr_product_count",
        "ocr_products",
        "usable_ocr_count",
        "usable_ocr",
        "pending_ocr_count",
        "pending_ocr",
        "matched_count",
        "matched",
        "auto_matched_count",
        "auto_matched",
        "review_required_count",
        "review_required",
        "unmatched_count",
        "unmatched",
        "janggi_linked",
        "auto_accepted",
    ]
    match_summary = {
        key: summary[key]
        for key in interesting
        if key in summary and isinstance(summary[key], (int, float))
    }
    if not match_summary:
        # Fallback: dump all int-like summary fields.
        match_summary = {
            key: value
            for key, value in summary.items()
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        }
    return {
        "totals": dict(totals),
        "match_summary": match_summary,
        "match_summary_raw_keys": sorted(summary.keys()),
        "per_document": per_doc,
        "notable_links": [d for row in per_doc for d in row.get("details") or []],
    }


class nullcontext:
    def __enter__(self):
        return None

    def __exit__(self, *args):
        return False


def main() -> None:
    print("running BEFORE (no name_price option absorb)...")
    before = _run_mode(_link_before)
    print("running AFTER (current)...")
    after = _run_mode(None)

    delta = {
        key: after["totals"].get(key, 0) - before["totals"].get(key, 0)
        for key in sorted(set(before["totals"]) | set(after["totals"]))
    }
    match_delta = {
        key: (after["match_summary"].get(key) or 0)
        - (before["match_summary"].get(key) or 0)
        for key in sorted(
            set(before["match_summary"]) | set(after["match_summary"])
        )
    }

    report = {
        "order_id": ORDER_ID,
        "documents": len(TARGET),
        "before": before,
        "after": after,
        "delta_totals": delta,
        "delta_match": match_delta,
        "gates": {
            "cross_product_merges_after": after["totals"].get("cross_product_merges", 0),
            "name_corrupted_after": after["totals"].get("name_corrupted", 0),
            "option_linked_improved": delta.get("option_linked", 0) > 0
            or delta.get("options_complete", 0) > 0,
            "auto_match_regression": match_delta.get("auto_matched", 0) < 0,
        },
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== TOTALS ===")
    print(f"{'metric':28} {'before':>8} {'after':>8} {'delta':>8}")
    for key in sorted(delta):
        print(
            f"{key:28} {before['totals'].get(key, 0):8} "
            f"{after['totals'].get(key, 0):8} {delta[key]:8}"
        )
    print("\n=== MATCH ===")
    for key in sorted(match_delta):
        b = before["match_summary"].get(key, 0) or 0
        a = after["match_summary"].get(key, 0) or 0
        print(f"{key:28} {b:8} {a:8} {match_delta[key]:8}")
    print("raw keys", after.get("match_summary_raw_keys"))
    print("\n=== NOTABLE AFTER LINKS ===")
    for item in after["notable_links"]:
        print(
            f"  {item['filename']}\t{item['name']!r}/{item['color']}/{item['size']}"
            f"\tq={item['qty']}\tabsorb={item['option_absorbs']}"
        )
    print("\ngates", report["gates"])
    print("wrote", OUT)


if __name__ == "__main__":
    main()
