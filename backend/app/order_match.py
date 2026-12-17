from __future__ import annotations

import json
import re
import time
import uuid
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Literal

from .color_aliases import color_match_key, normalize_color_key, resolve_color
from .ocr_review import merge_review_view
from .option_match_memory import apply_remembered_option_to_ocr, option_similarity
from .option_text_repair import _peel_style_color_code
from .order_excel import get_order_workbook
from .product_code import (
    codes_share_match,
    extract_product_codes,
    filter_codes_present_in_order,
    lookup_product_code_link,
    normalize_product_code,
    primary_product_code,
    product_codes_for_texts,
    upsert_product_code_link,
)
from .product_name_links import (
    group_repeat_review_rows,
    lookup_product_name_link,
    upsert_product_name_link,
)
from .supplier_alias import (
    load_alias_store,
    split_supplier_parts,
    suppliers_equivalent,
    suppliers_match_scope,
    suppliers_name_similar,
    unique_similar_order_supplier,
    upsert_alias,
)


BackendPath = Path(__file__).resolve().parents[1]
MatchPath = BackendPath / "storage" / "results" / "order-matches"
MatchPath.mkdir(parents=True, exist_ok=True)

MatchStatus = Literal["matched", "review_required", "unmatched"]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _norm(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace(" ", "").replace("\u3000", "")
    text = re.sub(r"[^\w가-힣]+", "", text, flags=re.UNICODE)
    return text.casefold().strip()


def _norm_color(value: Any) -> str:
    return color_match_key(value)


def _split_option(option: str | None) -> tuple[str | None, str | None]:
    if not option:
        return None, None
    parts = [part.strip() for part in str(option).split("/") if part.strip()]
    if not parts:
        return None, None
    if len(parts) == 1:
        return parts[0], None
    return parts[0], parts[-1]


def _option_key(color: Any, size: Any) -> str:
    color_text = _norm_color(color)
    size_text = _norm(size)
    if color_text and size_text:
        return f"{color_text}/{size_text}"
    return color_text or size_text


_FREE_SIZE_TOKENS = frozenset({"f", "free", "onesize", "os", "원사이즈"})


def _is_free_size(value: Any) -> bool:
    return _norm(value) in _FREE_SIZE_TOKENS


def _colors_equivalent(left: Any, right: Any) -> bool:
    a = _norm_color(left)
    b = _norm_color(right)
    if not a or not b:
        return False
    return a == b


def _option_soft_compatible(
    *,
    ocr_color: Any,
    ocr_size: Any,
    order_color: Any,
    order_size: Any,
    same_name_color_order_count: int,
) -> bool:
    """Allow auto-link when colors match a unique color-only order option.

    Order sheets often omit size (color-only option). OCR may still carry Free/L.
    Never merges different colors (브라운 vs 다크브라운). Never invents size.
    """
    if not _colors_equivalent(ocr_color, order_color):
        return False
    if order_size:
        return False
    # Color-only order row: OCR size may be missing, free, or an apparel letter.
    if same_name_color_order_count != 1:
        return False
    if ocr_size is None or str(ocr_size).strip() == "" or _is_free_size(ocr_size):
        return True
    # OCR has a concrete size but order does not track size — still unique color.
    return True


def _as_match_int(value: Any) -> int | None:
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


def _qty_consistency_bonus(
    ocr_qty: Any,
    order_qty: Any,
    missing_qty: Any,
) -> tuple[float, str | None]:
    """Secondary ranking signal only — never sole auto-confirm grounds."""
    qty = _as_match_int(ocr_qty)
    if qty is None:
        return 0.0, None
    ord_q = _as_match_int(order_qty) or 0
    miss_q = _as_match_int(missing_qty) or 0
    if miss_q > 0 and qty == miss_q:
        return 0.08, "qty_matches_existing_misong"
    if ord_q > 0 and qty == ord_q:
        return 0.06, "qty_matches_order_qty"
    if miss_q > 0 and abs(qty - miss_q) <= 1:
        return 0.03, "qty_near_existing_misong"
    if ord_q > 0 and abs(qty - ord_q) <= 1:
        return 0.02, "qty_near_order_qty"
    return 0.0, None


_DARK_COMPOUND = re.compile(
    r"^(?:d|dk|dark)[/_\-]?(?P<base>[a-z가-힣]{1,12})$",
    re.IGNORECASE,
)


def _dark_compound_color_score(ocr_color: Any, order_color: Any) -> tuple[float, str] | None:
    """Interpret D/BR · DK/BE style abbreviations against a real order color."""
    left = normalize_color_key(ocr_color)
    if not left or not order_color:
        return None
    match = _DARK_COMPOUND.match(left) or _DARK_COMPOUND.match(left.replace("/", ""))
    if not match:
        # Allow D/BR (slash kept by normalize_color_key).
        match = re.match(
            r"^(?:d|dk|dark)/(?P<base>[a-z가-힣]{1,12})$",
            left,
            re.IGNORECASE,
        )
    if not match:
        return None
    base_raw = match.group("base")
    base = resolve_color(base_raw)
    if not base:
        return None
    order_resolved = resolve_color(order_color) or str(order_color).strip()
    order_key = normalize_color_key(order_resolved)
    base_key = normalize_color_key(base)
    if not order_key or not base_key:
        return None
    darkish = any(
        token in order_resolved or normalize_color_key(token) in order_key
        for token in ("다크", "딥", "dark", "deep")
    )
    if darkish and (base_key in order_key or order_key.endswith(base_key)):
        return 0.92, "색상 약어(다크복합·옵션대조)"
    if order_key == base_key:
        # Plain beige/brown exists — dark abbr is only a weak hint.
        return 0.45, "색상 약어(베이스만·다크미확정)"
    return None


def _color_score_against_option(ocr_color: Any, order_color: Any) -> tuple[float, str]:
    """Color meaning score; catalog-aware fuzzy only as a soft boost."""
    if not ocr_color or not order_color:
        return option_similarity(ocr_color, order_color, kind="color")
    score, reason = option_similarity(ocr_color, order_color, kind="color")
    # Dark compounds (D/BR→딥브라운) may only get a partial stem hit (0.72);
    # still allow a stronger catalog-aware boost against the real option.
    compound = _dark_compound_color_score(ocr_color, order_color)
    if compound and compound[0] > score:
        score, reason = compound
    if score >= 0.88:
        return score, reason
    # Product-scoped fuzzy: unknown abbr vs this option's surface form.
    left = normalize_color_key(ocr_color)
    right = normalize_color_key(order_color)
    if left and right:
        ratio = SequenceMatcher(None, left, right).ratio()
        if ratio >= 0.75:
            boosted = max(score, round(ratio * 0.82, 4))
            if boosted > score:
                return boosted, "색상 유사(표기 근접)"
    return score, reason


def _best_color_score(
    *,
    ocr_color: Any,
    mapped_color: Any,
    order_color: Any,
) -> tuple[float, str]:
    """Prefer exact OCR color over a conflicting remembered rewrite.

    Learned mappings may boost weak OCR colors, but must not outrank a
    clear surface match (e.g. OCR 블랙 vs bad memory → 아이보리).
    """
    primary = _color_score_against_option(ocr_color, order_color)
    if mapped_color is None or str(mapped_color) == str(ocr_color or ""):
        return primary
    if primary[0] >= 0.88:
        return primary
    secondary = _color_score_against_option(mapped_color, order_color)
    if secondary[0] > primary[0]:
        # Cap below exact OCR matches so bad memory cannot create a tie.
        capped = min(float(secondary[0]), 0.86)
        if capped > primary[0]:
            return capped, f"{secondary[1]}(학습색)"
    return primary


def _size_score_against_option(ocr_size: Any, order_size: Any) -> tuple[float, str]:
    if not order_size:
        # Color-only order option: size is not a hard constraint.
        if ocr_size is None or str(ocr_size).strip() == "" or _is_free_size(ocr_size):
            return 1.0, "사이즈 생략(발주 옵션)"
        return 0.85, "사이즈 미관리 발주"
    if ocr_size is None or str(ocr_size).strip() == "":
        return 0.55, "OCR 사이즈 없음"
    return option_similarity(ocr_size, order_size, kind="size")


def _score_product_option_candidate(
    *,
    name_score: float,
    code_hit: bool,
    name_link_hit: bool,
    remembered_option: bool,
    ocr_color: Any,
    ocr_size: Any,
    ocr_qty: Any,
    order_row: dict[str, Any],
    order_color: Any,
    order_size: Any,
    mapped_color: Any = None,
) -> tuple[float, str, dict[str, Any]]:
    """Product-held option score: name first, then color/size, qty secondary."""
    color_s, color_r = _best_color_score(
        ocr_color=ocr_color,
        mapped_color=mapped_color if mapped_color is not None else ocr_color,
        order_color=order_color,
    )
    size_s, size_r = _size_score_against_option(ocr_size, order_size)
    qty_b, qty_r = _qty_consistency_bonus(
        ocr_qty, order_row.get("order_qty"), order_row.get("missing_qty")
    )

    color_conflict = bool(ocr_color) and bool(order_color) and color_s < 0.5
    size_conflict = (
        bool(ocr_size)
        and bool(order_size)
        and not _is_free_size(ocr_size)
        and size_s < 0.4
    )

    detail = {
        "name_score": round(name_score, 4),
        "color_score": round(color_s, 4),
        "color_reason": color_r,
        "size_score": round(size_s, 4),
        "size_reason": size_r,
        "qty_bonus": round(qty_b, 4),
        "qty_reason": qty_r,
        "code_hit": code_hit,
        "name_link_hit": name_link_hit,
    }

    if color_conflict or size_conflict:
        tag = "code_option_mismatch" if code_hit else "option_mismatch"
        rank = name_score * 0.5
        if code_hit:
            rank = max(rank, 0.55)
        detail["conflict"] = "color" if color_conflict else "size"
        return rank, tag, detail

    # Compatible option within the product family.
    if code_hit:
        tag = "code_option_ok"
    elif name_link_hit:
        tag = "remembered_name_ok"
    elif remembered_option:
        tag = "remembered_option_ok"
    elif color_s >= 0.88 and size_s >= 0.8:
        tag = "name_option_ok"
    elif color_s >= 0.72:
        tag = "name_option_soft"
    else:
        tag = "option_partial"

    rank = (
        name_score * 0.48
        + color_s * 0.32
        + size_s * 0.12
        + min(qty_b, 0.08) * 1.0
    )
    if code_hit:
        rank = max(rank, 0.92)
    if name_link_hit:
        rank = max(rank, name_score * 0.95)
    # Exact-ish option should stay high for legacy auto thresholds.
    if tag in {"name_option_ok", "code_option_ok", "remembered_name_ok", "remembered_option_ok"}:
        rank = max(rank, name_score)
    detail["rank_score"] = round(rank, 4)
    return rank, tag, detail


def _prepare_ocr_for_match(ocr: dict[str, Any]) -> dict[str, Any]:
    """Copy OCR row and peel trailing style color codes (e.g. BS-2368XBK → name + BK)."""
    prepared = dict(ocr)
    name = str(prepared.get("product_name") or "")
    peeled = _peel_style_color_code(name) if name else None
    if peeled:
        head, color_from_code = peeled
        prepared["product_name"] = head
        if not str(prepared.get("color") or "").strip() and color_from_code:
            prepared["color"] = color_from_code
    return prepared


def _norm_product_name(value: Any) -> str:
    """Normalize apparel name tokens for comparison only (thresholds unchanged)."""
    text = _norm(value)
    if not text:
        return ""
    # …오픈o921먹 / …나시0933검: style code + short color abbr glued after slash was stripped.
    text = re.sub(r"(\d{3,5})[가-힣]{1,4}$", r"\1", text)
    # …오픈0 921 → …오픈0921: trailing ops(o/0) + style code.
    glued = re.search(r"([o0])(\d{3,5})$", text)
    if glued and re.search(r"[가-힣]$", text[: glued.start()] or ""):
        text = f"{text[: glued.start()]}ops"
    else:
        # Trailing style codes only (…나시0933).
        text = re.sub(r"\d{3,5}$", "", text)
        # ops 가 단독 o / 0 으로만 읽힌 경우 (골덴반오픈o).
        if re.search(r"[가-힣][o0]$", text):
            text = f"{text[:-1]}ops"
    # 장끼/발주 표기: ops / 0PS / OPS ≈ 원피스
    for token in ("0ps", "ops"):
        if text.endswith(token) and len(text) > len(token):
            text = f"{text[: -len(token)]}원피스"
        else:
            text = text.replace(token, "원피스")
    # SET / set / Set ≈ 세트 (마인브이바지SET ↔ 마인브이바지세트)
    if text.endswith("set") and len(text) > 3:
        text = f"{text[:-3]}세트"
    else:
        text = text.replace("set", "세트")
    return text


def _char_overlap_score(left: str, right: str) -> float:
    """Shared-character Dice: length mismatch (SET vs 세트) still keeps stem credit."""
    if not left or not right:
        return 0.0
    from collections import Counter

    shared = sum((Counter(left) & Counter(right)).values())
    if shared <= 0:
        return 0.0
    return (2.0 * shared) / (len(left) + len(right))


def product_name_score(left: Any, right: Any) -> float:
    a = _norm_product_name(left)
    b = _norm_product_name(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.93
    seq = SequenceMatcher(None, a, b).ratio()
    overlap = _char_overlap_score(a, b)
    # Prefer sequence ratio, but lift near-misses when most characters agree.
    if overlap >= 0.86 and seq >= 0.55:
        return max(seq, min(0.92, overlap))
    if overlap >= 0.78 and seq >= 0.62:
        return max(seq, min(0.88, overlap))
    return max(seq, overlap * 0.9)


def _looks_like_style_code_name(value: Any) -> bool:
    text = _norm(value)
    if not text:
        return False
    return bool(re.fullmatch(r"[a-z]{0,4}-?\d{2,8}", text))


def collect_confirmed_ocr_products(
    *,
    document_ids: list[str],
    filename_by_id: dict[str, str],
) -> list[dict[str, Any]]:
    products: list[dict[str, Any]] = []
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
        supplier = view.get("supplier_display_name")
        supplier_status = view.get("supplier_status")
        for row in view.get("rows") or []:
            if row.get("row_candidate_status") != "candidate":
                continue
            fields = row.get("fields") or {}
            products.append(
                {
                    "document_id": document_id,
                    "filename": filename,
                    "row_id": row.get("row_id"),
                    "supplier": supplier,
                    "supplier_status": supplier_status,
                    "product_name": (fields.get("product_name") or {}).get("value"),
                    "color": (fields.get("color") or {}).get("value"),
                    "size": (fields.get("size") or {}).get("value"),
                    "quantity": (fields.get("quantity") or {}).get("value"),
                    "row_type": row.get("row_type") or "unknown",
                    "confirmed": bool(row.get("confirmed")),
                    "auto_confirmable": bool(row.get("auto_confirmable")),
                    "auto_accepted": bool(row.get("auto_accepted")),
                    "decision": row.get("decision"),
                    "review_required": bool(row.get("review_required")),
                    "raw_texts": row.get("raw_texts") or [],
                    "combined_text": row.get("combined_text") or "",
                    # Keep ※/M+/M- tokens from parser for receiving (not for name match).
                    "misong_markers": list(row.get("misong_markers") or []),
                    # 깜장콩: operator-marked red-circle receive flag.
                    "circled_receive": row.get("circled_receive"),
                }
            )
    return products


def _auto_link_filename_aliases(
    *,
    order_rows: list[dict[str, Any]],
    ocr_products: list[dict[str, Any]],
) -> dict[str, Any]:
    """Persist janggi/OCR supplier aliases onto unique order suppliers.

    Exact stem match first; otherwise unique fuzzy (키키.pdf → 키키샵).
    Canonical side is always the order-sheet supplier name.
    """
    order_suppliers = {
        str(row.get("supplier")).strip()
        for row in order_rows
        if row.get("supplier")
    }
    linked = []
    seen_pairs: set[tuple[str, str]] = set()
    for ocr in ocr_products:
        filename = ocr.get("filename") or ""
        stem = Path(str(filename)).stem
        ocr_supplier = str(ocr.get("supplier") or stem).strip()
        if not ocr_supplier:
            continue
        order_supplier = None
        for candidate in order_suppliers:
            if _norm(stem) == _norm(candidate) or _norm(ocr_supplier) == _norm(candidate):
                order_supplier = candidate
                break
        if order_supplier is None:
            order_supplier = unique_similar_order_supplier(
                ocr_supplier,
                order_suppliers,
            ) or unique_similar_order_supplier(stem, order_suppliers)
        if not order_supplier:
            continue
        if _norm(ocr_supplier) == _norm(order_supplier):
            continue
        if not (
            _norm(stem) == _norm(order_supplier)
            or suppliers_name_similar(ocr_supplier, order_supplier)
            or suppliers_name_similar(stem, order_supplier)
        ):
            continue
        pair = (_norm(order_supplier), _norm(ocr_supplier))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        result = upsert_alias(
            order_supplier=order_supplier,
            alias=ocr_supplier,
            confirm=True,
        )
        if result.get("status") == "confirmed":
            linked.append({"order_supplier": order_supplier, "alias": ocr_supplier})
    return {"linked": linked, "count": len(linked)}


def _order_row_key(order_row: dict[str, Any]) -> str:
    excel_row = order_row.get("excel_row")
    if excel_row is not None:
        return f"excel:{excel_row}"
    return (
        f"row:{_norm(order_row.get('supplier'))}|"
        f"{_norm(order_row.get('product_name'))}|"
        f"{_norm(order_row.get('option'))}|"
        f"{order_row.get('barcode')}"
    )


def _build_summary(
    *,
    order_rows: list[dict[str, Any]],
    ocr_products: list[dict[str, Any]],
    usable_ocr: list[dict[str, Any]],
    pending_ocr: list[dict[str, Any]],
    matches: list[dict[str, Any]],
    order_rows_not_in_janggi: list[dict[str, Any]],
) -> dict[str, Any]:
    qty_extracted = sum(1 for item in ocr_products if item.get("quantity") is not None)
    matched = sum(item["status"] == "matched" for item in matches)
    review_required = sum(item["status"] == "review_required" for item in matches)
    unmatched = sum(item["status"] == "unmatched" for item in matches)
    human_confirm_rows = review_required + unmatched
    name_link_reuse = sum(
        1
        for item in matches
        if item.get("status") == "matched"
        and (
            "auto_match_learned_product_name" in (item.get("reasons") or [])
            or "applied_remembered_product_name_link" in (item.get("reasons") or [])
        )
    )
    option_review = sum(
        1
        for item in matches
        if item.get("status") == "review_required"
        and any(
            r in (item.get("reasons") or [])
            for r in (
                "product_code_match_color_or_size_conflict",
                "product_code_match_option_ambiguous",
                "ambiguous_or_partial_product_match",
            )
        )
    )
    usable_count = len(usable_ocr)
    link_rate = round(matched / usable_count, 4) if usable_count else None
    extract_rate = (
        round(usable_count / len(ocr_products), 4) if ocr_products else None
    )
    qty_extract_rate = (
        round(qty_extracted / len(ocr_products), 4) if ocr_products else None
    )
    return {
        # Janggi-centric KPIs (primary)
        "janggi_product_rows": len(ocr_products),
        "janggi_usable_rows": usable_count,
        "janggi_qty_extracted": qty_extracted,
        "janggi_extract_rate": extract_rate,
        "janggi_qty_extract_rate": qty_extract_rate,
        "janggi_linked_to_order": matched,
        "janggi_link_review_required": review_required,
        "janggi_unlinked": unmatched,
        "human_confirm_rows": human_confirm_rows,
        "learned_name_link_matched": name_link_reuse,
        "option_or_ambiguous_review_rows": option_review,
        "janggi_order_link_rate": link_rate,
        "pending_ocr_not_ready": len(pending_ocr),
        "order_rows": len(order_rows),
        "order_rows_not_in_janggi": len(order_rows_not_in_janggi),
        # Compatibility aliases (meanings shifted to janggi-driven matches)
        "ocr_product_rows": len(ocr_products),
        "usable_ocr": usable_count,
        "auto_confirmable_ocr": sum(1 for item in ocr_products if item.get("auto_confirmable")),
        "match_count": len(matches),
        "matched": matched,
        "review_required": review_required,
        "unmatched": unmatched,
        "unmatched_ocr": unmatched,
        "unmatched_order": len(order_rows_not_in_janggi),
    }


def match_order_to_ocr(
    *,
    order_id: str,
    document_ids: list[str],
    filename_by_id: dict[str, str],
) -> dict[str, Any]:
    """Link 장끼(OCR) rows to 발주 options. Matching starts from janggi, not order rows.

    Thresholds: name floor 0.75, soft unique auto ≥0.80 (color/option already OK),
    high-confidence ≥0.92, gap auto when top≥0.92 and lead≥0.10 with option OK.
    Option mismatch never auto-merges. Unlinked order rows are listed separately and
    are not treated as match failures.
    """
    order = get_order_workbook(order_id)
    order_rows = list(order.get("rows") or [])
    ocr_products = collect_confirmed_ocr_products(
        document_ids=document_ids,
        filename_by_id=filename_by_id,
    )
    alias_links = _auto_link_filename_aliases(
        order_rows=order_rows,
        ocr_products=ocr_products,
    )
    alias_store = load_alias_store()

    usable_ocr_raw = [
        item
        for item in ocr_products
        if item.get("supplier_status") == "confirmed"
        and item.get("product_name")
        and item.get("quantity") is not None
        and item.get("row_type") in {"sale", "return", "exchange"}
        and (
            item.get("confirmed")
            or item.get("auto_confirmable")
            or item.get("auto_accepted")
            or item.get("decision") == "auto_confirmable"
        )
        and not item.get("review_required")
    ]
    # Type B guard: same OCR document+row identity at most once (keep first).
    usable_ocr: list[dict[str, Any]] = []
    seen_ocr_ids: set[str] = set()
    for item in usable_ocr_raw:
        oid = f"{item.get('document_id')}|{item.get('row_id')}"
        if oid in seen_ocr_ids:
            continue
        seen_ocr_ids.add(oid)
        usable_ocr.append(item)
    pending_ocr = [item for item in ocr_products if item not in usable_ocr_raw]

    matches: list[dict[str, Any]] = []
    # Tracks order options that received ≥1 OCR link (for absent-from-janggi list).
    # Does NOT block a second distinct OCR row from linking the same option (Type A).
    used_order_keys: set[str] = set()

    for raw_ocr in usable_ocr:
        ocr = _prepare_ocr_for_match(raw_ocr)
        supplier_parts = split_supplier_parts(ocr.get("supplier")) or [
            str(ocr.get("supplier") or "").strip()
        ]
        supplier_parts = [part for part in supplier_parts if part]
        if not supplier_parts and ocr.get("filename"):
            supplier_parts = split_supplier_parts(ocr.get("filename"))

        mapped_color = ocr.get("color")
        mapped_size = ocr.get("size")
        memory_notes: list[str] = []
        for part in supplier_parts or [None]:
            color_i, size_i, notes_i = apply_remembered_option_to_ocr(
                supplier=part,
                product_name=ocr.get("product_name"),
                color=ocr.get("color"),
                size=ocr.get("size"),
            )
            if notes_i:
                mapped_color, mapped_size, memory_notes = color_i, size_i, list(notes_i)
                break
            mapped_color, mapped_size = color_i, size_i

        # Compound OCR supplier (e.g. "버튼,깜장콩") → union of matching order rows.
        supplier_order_rows = [
            row
            for row in order_rows
            if suppliers_match_scope(ocr.get("supplier") or ocr.get("filename"), row.get("supplier"), alias_store)
            or any(
                suppliers_equivalent(part, row.get("supplier"), alias_store)
                for part in supplier_parts
            )
        ]
        # Deduplicate by excel_row while preserving order.
        seen_excel: set[int] = set()
        deduped_rows: list[dict[str, Any]] = []
        for row in supplier_order_rows:
            try:
                key = int(row.get("excel_row") or 0)
            except (TypeError, ValueError):
                key = id(row)
            if key in seen_excel:
                continue
            seen_excel.add(key)
            deduped_rows.append(row)
        supplier_order_rows = deduped_rows

        order_names = [str(row.get("product_name") or "") for row in supplier_order_rows]
        ocr_code_info = primary_product_code(ocr.get("product_name"))
        ocr_codes_raw = extract_product_codes(ocr.get("product_name"))
        # If product_name alone misses paren/slash codes, also read combined OCR line.
        combined_codes = extract_product_codes(ocr.get("combined_text"))
        if combined_codes:
            seen_norm = {item["normalized"] for item in ocr_codes_raw}
            for item in combined_codes:
                if item["normalized"] not in seen_norm:
                    ocr_codes_raw.append(item)
                    seen_norm.add(item["normalized"])
            if not ocr_code_info:
                ocr_code_info = primary_product_code(ocr.get("combined_text"))
        ocr_codes = filter_codes_present_in_order(ocr_codes_raw, order_names)
        if not ocr_codes and ocr_code_info:
            # Learned supplier code link may still apply when OCR code not yet on sheet form.
            link = None
            for part in supplier_parts:
                link = lookup_product_code_link(
                    supplier=part,
                    ocr_code=ocr_code_info.get("normalized"),
                )
                if link:
                    break
            if link:
                ocr_codes = [
                    {
                        **ocr_code_info,
                        "normalized": normalize_product_code(link.get("ocr_code")),
                        "confidence": "high",
                        "source": "learned_link",
                    }
                ]
                memory_notes = list(memory_notes or []) + ["applied_remembered_product_code_link"]
        ocr_code_set = {item["normalized"] for item in ocr_codes}
        _conf_rank = {"high": 0, "medium": 1, "low": 2}
        code_confidence = None
        if ocr_codes:
            # Worst confidence among accepted codes (safer for auto-confirm).
            code_confidence = max(
                ocr_codes,
                key=lambda item: _conf_rank.get(str(item.get("confidence") or "low"), 9),
            ).get("confidence")
        # Attach for UI / debug (non-destructive).
        ocr["product_codes"] = ocr_codes_raw
        ocr["product_code_normalized"] = (
            next(iter(ocr_code_set)) if len(ocr_code_set) == 1 else None
        )
        ocr["supplier_parts"] = supplier_parts

        name_link = None
        for part in supplier_parts:
            name_link = lookup_product_name_link(
                supplier=part,
                ocr_product_name=ocr.get("product_name"),
            )
            if name_link:
                break
        linked_order_name = (
            str(name_link.get("order_product_name") or "").strip() if name_link else ""
        )
        # Ignore bad remembered links (e.g. 바지SET → 치마set) when OCR↔order
        # names share too few characters after SET/세트 normalization.
        if linked_order_name and not _looks_like_style_code_name(linked_order_name):
            if product_name_score(ocr.get("product_name"), linked_order_name) < 0.72:
                linked_order_name = ""
                name_link = None
        if name_link:
            memory_notes = list(memory_notes or []) + ["applied_remembered_product_name_link"]

        # Candidates: name similarity OR shared product code (never drop code hits).
        candidate_rows: list[tuple[float, dict[str, Any], str | None, str | None, bool]] = []
        for order_row in supplier_order_rows:
            name_score = product_name_score(ocr.get("product_name"), order_row.get("product_name"))
            order_code_set = product_codes_for_texts(order_row.get("product_name"))
            whole = normalize_product_code(order_row.get("product_name"))
            if whole:
                order_code_set.add(whole)
            # Include digit-core equivalence (BS2276 ↔ 2276), not only set intersection.
            code_hit = codes_share_match(ocr_code_set, order_code_set)
            name_link_hit = bool(
                linked_order_name
                and _norm(linked_order_name) == _norm(order_row.get("product_name"))
            )
            if name_link_hit:
                name_score = max(name_score, 1.0)
            if not code_hit and not name_link_hit and name_score < 0.75:
                continue
            # Code match elevates weak name scores so LE2326 ↔ long Korean name stays.
            if code_hit:
                name_score = max(name_score, 0.95)
            color, size = _split_option(order_row.get("option"))
            candidate_rows.append((name_score, order_row, color, size, code_hit))

        # Product-first: keep all product candidates; score options inside that family.
        # Mid-confidence name + color abbr mismatch must become review, not silent drop.
        scored: list[tuple[float, dict[str, Any], str, dict[str, Any]]] = []
        for name_score, order_row, color, size, code_hit in candidate_rows:
            name_link_hit = bool(
                linked_order_name
                and _norm(linked_order_name) == _norm(order_row.get("product_name"))
            )
            remembered_option = bool(
                memory_notes
                and (mapped_color != ocr.get("color") or mapped_size != ocr.get("size"))
            )
            # Legacy soft path: unique color-only order option.
            # Soft-match on OCR surface color only — remembered rewrites are
            # scored below and capped so they cannot fabricate uniqueness.
            same_color_count = sum(
                1
                for other_score, _other_row, other_color, _other_size, _code in candidate_rows
                if other_score >= 0.75 and _colors_equivalent(ocr.get("color"), other_color)
            )
            if _option_soft_compatible(
                ocr_color=ocr.get("color"),
                ocr_size=ocr.get("size") if ocr.get("size") not in (None, "") else mapped_size,
                order_color=color,
                order_size=size,
                same_name_color_order_count=same_color_count,
            ):
                if code_hit:
                    tag = "code_option_ok"
                elif name_link_hit:
                    tag = "remembered_name_ok"
                else:
                    tag = "name_option_ok"
                detail = {
                    "name_score": round(name_score, 4),
                    "color_score": 1.0,
                    "color_reason": "색상 동일(소프트)",
                    "size_score": 1.0,
                    "size_reason": "사이즈 생략(발주 옵션)",
                    "qty_bonus": 0.0,
                    "rank_score": round(name_score, 4),
                }
                scored.append((name_score, order_row, tag, detail))
                continue

            rank, tag, detail = _score_product_option_candidate(
                name_score=name_score,
                code_hit=code_hit,
                name_link_hit=name_link_hit,
                remembered_option=remembered_option,
                ocr_color=ocr.get("color"),
                mapped_color=mapped_color,
                ocr_size=mapped_size,
                ocr_qty=ocr.get("quantity"),
                order_row=order_row,
                order_color=color,
                order_size=size,
            )
            scored.append((rank, order_row, tag, detail))

        scored.sort(key=lambda item: item[0], reverse=True)
        status: MatchStatus
        selected = None
        reasons: list[str] = []
        score = 0.0
        top_detail: dict[str, Any] | None = scored[0][3] if scored else None

        ok_tags = {
            "name_option_ok",
            "remembered_option_ok",
            "remembered_name_ok",
            "code_option_ok",
        }
        soft_ok_tags = ok_tags | {"name_option_soft"}
        code_ok = [item for item in scored if item[2] == "code_option_ok"]
        # Unique product under this code (distinct order product names).
        code_products = {
            str((item[1].get("product_name") or "")).strip() for item in code_ok
        }
        remembered_name_ok = [item for item in scored if item[2] == "remembered_name_ok"]

        exact = [item for item in scored if item[0] >= 0.92 and item[2] in ok_tags]
        soft_exact = [
            item
            for item in scored
            if item[2] in soft_ok_tags
            and float((item[3] or {}).get("color_score") or 0) >= 0.88
            and float((item[3] or {}).get("name_score") or item[0]) >= 0.92
        ]
        if (
            len(code_ok) == 1
            and code_confidence in {None, "high", "medium"}
            and code_ok[0][2] == "code_option_ok"
        ):
            selected = code_ok[0][1]
            score = code_ok[0][0]
            status = "matched"
            reasons.append("auto_match_product_code")
            reasons.append("product_code_unique_option")
            top_detail = code_ok[0][3]
        elif len(code_ok) > 1 and len(code_products) == 1:
            # Same product code, multiple options — pick by color meaning, not exact key only.
            color_ranked = sorted(
                code_ok,
                key=lambda item: float((item[3] or {}).get("color_score") or 0),
                reverse=True,
            )
            best_color = float((color_ranked[0][3] or {}).get("color_score") or 0)
            second_color = (
                float((color_ranked[1][3] or {}).get("color_score") or 0)
                if len(color_ranked) > 1
                else 0.0
            )
            if best_color >= 0.88 and (best_color - second_color) >= 0.12:
                selected = color_ranked[0][1]
                score = color_ranked[0][0]
                status = "matched"
                reasons.append("auto_match_product_code")
                reasons.append("product_code_color_unique_option")
                reasons.append("product_first_option_score")
                top_detail = color_ranked[0][3]
            else:
                status = "review_required"
                reasons.append("product_code_match_option_ambiguous")
                selected = None
                score = color_ranked[0][0]
                top_detail = color_ranked[0][3]
        elif len(code_ok) > 1 and len(code_products) > 1:
            status = "review_required"
            reasons.append("product_code_matches_multiple_products")
            score = code_ok[0][0]
            top_detail = code_ok[0][3]
        elif len(remembered_name_ok) == 1 and remembered_name_ok[0][2] in ok_tags:
            selected = remembered_name_ok[0][1]
            score = remembered_name_ok[0][0]
            status = "matched"
            reasons.append("auto_match_learned_product_name")
            reasons.extend(memory_notes or ["applied_remembered_product_name_link"])
            top_detail = remembered_name_ok[0][3]
        elif len(exact) == 1:
            selected = exact[0][1]
            score = exact[0][0]
            status = "matched"
            reasons.append("auto_match_high_confidence")
            if exact[0][2] == "remembered_option_ok":
                reasons.extend(memory_notes or ["applied_remembered_option_rule"])
            if exact[0][2] == "remembered_name_ok":
                reasons.extend(memory_notes or ["applied_remembered_product_name_link"])
            if exact[0][2] == "code_option_ok":
                reasons.append("auto_match_product_code")
            top_detail = exact[0][3]
        elif len(soft_exact) == 1:
            selected = soft_exact[0][1]
            score = soft_exact[0][0]
            status = "matched"
            reasons.append("auto_match_product_first_option")
            reasons.append("product_first_option_score")
            top_detail = soft_exact[0][3]
        elif len(exact) > 1:
            status = "review_required"
            reasons.append("multiple_exact_option_matches")
        elif (
            len(scored) == 1
            and scored[0][2] in soft_ok_tags
            and scored[0][0] >= 0.75
            and float((scored[0][3] or {}).get("color_score") or 0) >= 0.72
        ):
            # Single compatible candidate at ≥0.75 (unique color/name path).
            selected = scored[0][1]
            score = scored[0][0]
            status = "matched"
            reasons.append(
                "auto_match_product_code"
                if scored[0][2] == "code_option_ok"
                else "auto_match_similar_name"
            )
            reasons.append("product_first_option_score")
            if scored[0][2] == "remembered_option_ok":
                reasons.extend(memory_notes or ["applied_remembered_option_rule"])
            if scored[0][2] == "remembered_name_ok":
                reasons.extend(memory_notes or ["applied_remembered_product_name_link"])
            top_detail = scored[0][3]
        elif (
            len(scored) >= 2
            and scored[0][2] in soft_ok_tags
            and float((scored[0][3] or {}).get("color_score") or 0) >= 0.88
            and float((scored[0][3] or {}).get("name_score") or 0) >= 0.92
            and (scored[0][0] - scored[1][0]) >= 0.10
        ):
            selected = scored[0][1]
            score = scored[0][0]
            status = "matched"
            reasons.append(
                "auto_match_product_code"
                if scored[0][2] == "code_option_ok"
                else "auto_match_score_gap"
            )
            reasons.append("product_first_option_score")
            if scored[0][2] == "remembered_option_ok":
                reasons.extend(memory_notes or ["applied_remembered_option_rule"])
            if scored[0][2] == "remembered_name_ok":
                reasons.extend(memory_notes or ["applied_remembered_product_name_link"])
            top_detail = scored[0][3]
        elif (
            # Unique color-ok option among same product family; OCR name may be
            # slightly garbled (루리 원패스회 vs 후드롱ops) but color uniquely wins.
            len(scored) >= 2
            and scored[0][2] in soft_ok_tags
            and float((scored[0][3] or {}).get("color_score") or 0) >= 0.95
            and float((scored[0][3] or {}).get("name_score") or 0) >= 0.75
            and all(item[2] == "option_mismatch" for item in scored[1:])
            and (scored[0][0] - scored[1][0]) >= 0.20
        ):
            selected = scored[0][1]
            score = scored[0][0]
            status = "matched"
            reasons.append("auto_match_unique_color_among_product_options")
            reasons.append("product_first_option_score")
            top_detail = scored[0][3]
        elif any(item[2] in {"code_option_mismatch", "option_mismatch", "option_partial"} for item in scored):
            # Product identified but option unclear — keep for review (never unmatched).
            status = "review_required"
            reasons.append(
                "product_code_match_color_or_size_conflict"
                if any(item[2] == "code_option_mismatch" for item in scored)
                else "product_identified_option_uncertain"
            )
            reasons.append("product_first_held_for_review")
            if scored:
                score = scored[0][0]
                top_detail = scored[0][3]
                # Surface the most likely option for desk review without auto-confirm.
                if float((scored[0][3] or {}).get("name_score") or 0) >= 0.75:
                    reasons.append("top_option_suggestion_available")
        elif len(scored) >= 1:
            status = "review_required"
            reasons.append("ambiguous_or_partial_product_match")
            top_detail = scored[0][3]
        else:
            status = "unmatched"
            reasons.append("no_order_candidate")

        if selected is not None:
            used_order_keys.add(_order_row_key(selected))
            # Always learn under the matched order supplier (never compound "A,B").
            learn_supplier = str(selected.get("supplier") or "").strip() or (
                supplier_parts[0] if supplier_parts else None
            )
            # Learn supplier-scoped code ↔ order product when code auto-matched.
            if ocr_code_set and "auto_match_product_code" in reasons:
                code_value = next(iter(ocr_code_set))
                upsert_product_code_link(
                    supplier=learn_supplier,
                    ocr_code=code_value,
                    order_product_name=selected.get("product_name"),
                    ocr_product_name=ocr.get("product_name"),
                )
            # Learn OCR Korean/name → order product for reuse (supplier-scoped).
            if _norm(ocr.get("product_name")) != _norm(selected.get("product_name")):
                upsert_product_name_link(
                    supplier=learn_supplier,
                    ocr_product_name=ocr.get("product_name"),
                    order_product_name=selected.get("product_name"),
                )

        # Explicit 3-tier confidence for UI / batch review (not only score).
        if status == "matched" and (
            "auto_match_high_confidence" in reasons
            or "auto_match_score_gap" in reasons
            or "auto_match_product_code" in reasons
            or "auto_match_learned_product_name" in reasons
            or any(r.startswith("applied_remembered_") for r in reasons)
            or "manual_match" in reasons
        ):
            confidence_tier = "HIGH"
        elif status == "matched":
            confidence_tier = "MEDIUM"
        elif status == "review_required":
            confidence_tier = "MEDIUM"
        else:
            confidence_tier = "LOW"

        matches.append(
            {
                "match_id": str(uuid.uuid4()),
                "status": status,
                "reasons": reasons,
                "confidence_tier": confidence_tier,
                "match_score": round(score, 4) if selected or score else None,
                "direction": "janggi_to_order",
                "order_row": selected,
                # Review-only hint: most likely option without auto-confirm.
                "suggested_order_row": (
                    None
                    if selected is not None
                    else (scored[0][1] if scored and status == "review_required" else None)
                ),
                "ocr_product": ocr,
                "candidate_order_rows": [item[1] for item in scored[:5]],
                "candidate_scores": [
                    {
                        "excel_row": item[1].get("excel_row"),
                        "product_name": item[1].get("product_name"),
                        "option": item[1].get("option"),
                        "order_qty": item[1].get("order_qty"),
                        "missing_qty": item[1].get("missing_qty"),
                        "tag": item[2],
                        "rank_score": round(float(item[0]), 4),
                        **(item[3] or {}),
                    }
                    for item in scored[:5]
                ],
                "option_score_detail": top_detail,
                # Keep legacy key for older UI/tools that still look at OCR candidates.
                "candidate_ocr_products": [],
                "manual_override": None,
                "option_memory_notes": memory_notes,
                "product_code_match": {
                    "ocr_codes": ocr_codes_raw,
                    "matched_codes": sorted(ocr_code_set),
                    "code_confidence": code_confidence,
                },
            }
        )

    order_rows_not_in_janggi = [
        row for row in order_rows if _order_row_key(row) not in used_order_keys
    ]

    payload = {
        "match_run_id": str(uuid.uuid4()),
        "order_id": order_id,
        "created_at": _now(),
        "document_ids": document_ids,
        "match_direction": "janggi_to_order",
        "alias_auto_links": alias_links,
        "summary": _build_summary(
            order_rows=order_rows,
            ocr_products=ocr_products,
            usable_ocr=usable_ocr,
            pending_ocr=pending_ocr,
            matches=matches,
            order_rows_not_in_janggi=order_rows_not_in_janggi,
        ),
        "matches": matches,
        "order_rows_not_in_janggi": order_rows_not_in_janggi,
        "repeat_review_groups": group_repeat_review_rows(matches),
        # Janggi rows already live in matches; keep empty list for API compatibility.
        "unmatched_ocr_products": [
            item["ocr_product"] for item in matches if item["status"] == "unmatched"
        ],
        "pending_ocr_products": pending_ocr,
    }
    path = MatchPath / f"{payload['match_run_id']}.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return payload


def load_match_run(match_run_id: str) -> dict[str, Any]:
    path = MatchPath / f"{match_run_id}.json"
    if not path.is_file():
        raise FileNotFoundError("발주 대조 결과를 찾을 수 없습니다.")
    return json.loads(path.read_text(encoding="utf-8"))


def override_match(
    *,
    match_run_id: str,
    match_id: str,
    order_excel_row: int | None = None,
    ocr_document_id: str | None = None,
    ocr_row_id: str | None = None,
    clear: bool = False,
    disposition: str | None = None,
    disposition_reason: str | None = None,
) -> dict[str, Any]:
    data = load_match_run(match_run_id)
    target = next((item for item in data["matches"] if item["match_id"] == match_id), None)
    if target is None:
        raise FileNotFoundError("대조 항목을 찾을 수 없습니다.")

    if clear:
        target["manual_override"] = None
        target["order_row"] = None
        target["status"] = "unmatched"
        target["reasons"] = ["manual_clear"]
        target.pop("disposition", None)
        target.pop("disposition_reason", None)
    elif disposition == "non_order":
        target["disposition"] = "non_order"
        target["disposition_reason"] = disposition_reason or "non_order"
        target["manual_override"] = {
            "disposition": "non_order",
            "reason": disposition_reason,
            "updated_at": _now(),
        }
        target["status"] = "unmatched"
        target["reasons"] = ["non_order_disposition"]
        # Keep out of open unmatched list used by receiving/desk.
        data["unmatched_ocr_products"] = [
            item["ocr_product"]
            for item in data["matches"]
            if item.get("status") == "unmatched"
            and item.get("ocr_product")
            and item.get("disposition") != "non_order"
        ]
    else:
        override = {
            "order_excel_row": order_excel_row,
            "ocr_document_id": ocr_document_id,
            "ocr_row_id": ocr_row_id,
            "updated_at": _now(),
        }
        if order_excel_row is not None:
            from .order_worksheet import resolve_order_row_for_link

            selected = resolve_order_row_for_link(str(data["order_id"]), int(order_excel_row))
            if selected is None:
                raise ValueError("선택한 발주 행을 찾을 수 없습니다.")
            target["order_row"] = selected
            target["status"] = "matched"
            target["reasons"] = ["manual_match"]
            target.pop("disposition", None)
            target.pop("disposition_reason", None)
            ocr_prod = target.get("ocr_product") or {}
            if ocr_prod.get("product_name") and selected.get("product_name"):
                upsert_product_name_link(
                    supplier=selected.get("supplier") or ocr_prod.get("supplier"),
                    ocr_product_name=ocr_prod.get("product_name"),
                    order_product_name=selected.get("product_name"),
                )
                order_color, order_size = _split_option(selected.get("option"))
                from .option_match_memory import upsert_option_rule

                if ocr_prod.get("color") and order_color:
                    upsert_option_rule(
                        supplier=selected.get("supplier") or ocr_prod.get("supplier"),
                        product_name=ocr_prod.get("product_name"),
                        kind="color",
                        janggi_value=ocr_prod.get("color"),
                        order_value=order_color,
                    )
                if ocr_prod.get("size") and order_size:
                    upsert_option_rule(
                        supplier=selected.get("supplier") or ocr_prod.get("supplier"),
                        product_name=ocr_prod.get("product_name"),
                        kind="size",
                        janggi_value=ocr_prod.get("size"),
                        order_value=order_size,
                    )
        if ocr_document_id and ocr_row_id:
            ocr = None
            pool = list(data.get("pending_ocr_products") or [])
            pool.extend(data.get("unmatched_ocr_products") or [])
            for row in data["matches"]:
                if row.get("ocr_product"):
                    pool.append(row["ocr_product"])
                pool.extend(row.get("candidate_ocr_products") or [])
            for item in pool:
                if item.get("document_id") == ocr_document_id and item.get("row_id") == ocr_row_id:
                    ocr = item
                    break
            if ocr is None and target.get("ocr_product"):
                current = target["ocr_product"]
                if (
                    current.get("document_id") == ocr_document_id
                    and current.get("row_id") == ocr_row_id
                ):
                    ocr = current
            if ocr is None:
                raise ValueError("선택한 OCR 상품을 찾을 수 없습니다.")
            target["ocr_product"] = ocr
            if target.get("order_row"):
                target["status"] = "matched"
                target["reasons"] = ["manual_match"]
        target["manual_override"] = override

    order_rows_not_in_janggi = list(data.get("order_rows_not_in_janggi") or [])
    linked_keys = {
        _order_row_key(item["order_row"])
        for item in data["matches"]
        if item.get("order_row") and item.get("status") == "matched"
    }
    # Refresh not-in-janggi list from remaining order rows when possible.
    try:
        order = get_order_workbook(data["order_id"])
        order_rows_not_in_janggi = [
            row for row in (order.get("rows") or []) if _order_row_key(row) not in linked_keys
        ]
        data["order_rows_not_in_janggi"] = order_rows_not_in_janggi
    except FileNotFoundError:
        data["order_rows_not_in_janggi"] = [
            row for row in order_rows_not_in_janggi if _order_row_key(row) not in linked_keys
        ]

    ocr_products = [
        item["ocr_product"] for item in data["matches"] if item.get("ocr_product")
    ]
    ocr_products.extend(data.get("pending_ocr_products") or [])
    usable_ocr = [item["ocr_product"] for item in data["matches"] if item.get("ocr_product")]
    data["unmatched_ocr_products"] = [
        item["ocr_product"]
        for item in data["matches"]
        if item.get("status") == "unmatched"
        and item.get("ocr_product")
        and item.get("disposition") != "non_order"
    ]
    try:
        all_order_rows = list(get_order_workbook(data["order_id"]).get("rows") or [])
    except FileNotFoundError:
        all_order_rows = list(data.get("order_rows_not_in_janggi") or [])
        for item in data["matches"]:
            if item.get("order_row"):
                all_order_rows.append(item["order_row"])
    data["summary"] = _build_summary(
        order_rows=all_order_rows,
        ocr_products=ocr_products,
        usable_ocr=usable_ocr,
        pending_ocr=list(data.get("pending_ocr_products") or []),
        matches=data["matches"],
        order_rows_not_in_janggi=list(data.get("order_rows_not_in_janggi") or []),
    )
    data["updated_at"] = _now()
    path = MatchPath / f"{match_run_id}.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return data


def rematch_preserving_manual_overrides(
    *,
    order_id: str,
    document_ids: list[str],
    filename_by_id: dict[str, str],
    previous_match: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Re-run auto match with current rules; restore prior manual links by row identity."""
    overrides: list[tuple[str, str, int]] = []
    if previous_match:
        for item in previous_match.get("matches") or []:
            manual = item.get("manual_override") or {}
            if item.get("status") != "matched":
                continue
            excel_row = manual.get("order_excel_row")
            if excel_row is None and item.get("order_row"):
                excel_row = (item.get("order_row") or {}).get("excel_row")
            if excel_row is None:
                continue
            # Only preserve explicit manual overrides (not pure auto matches).
            if not manual and "manual_match" not in (item.get("reasons") or []):
                continue
            ocr = item.get("ocr_product") or {}
            doc_id = str(ocr.get("document_id") or "")
            row_id = str(ocr.get("row_id") or "")
            if doc_id and row_id:
                overrides.append((doc_id, row_id, int(excel_row)))

    fresh = match_order_to_ocr(
        order_id=order_id,
        document_ids=document_ids,
        filename_by_id=filename_by_id,
    )
    for doc_id, row_id, excel_row in overrides:
        target = next(
            (
                item
                for item in fresh.get("matches") or []
                if (item.get("ocr_product") or {}).get("document_id") == doc_id
                and (item.get("ocr_product") or {}).get("row_id") == row_id
            ),
            None,
        )
        if target is None:
            continue
        try:
            override_match(
                match_run_id=str(fresh["match_run_id"]),
                match_id=str(target["match_id"]),
                order_excel_row=excel_row,
                ocr_document_id=doc_id,
                ocr_row_id=row_id,
                clear=False,
            )
        except (FileNotFoundError, ValueError):
            continue
    return load_match_run(str(fresh["match_run_id"]))


def ocr_product_snapshot_from_review(
    *,
    document_id: str,
    row_id: str,
    filename: str | None = None,
) -> dict[str, Any] | None:
    """Build an OCR product dict from the live review view for one row."""
    try:
        view = merge_review_view(
            document_id=document_id,
            filename=filename,
            dpi=200,
            source="rendered",
            page_number=1,
        )
    except FileNotFoundError:
        return None
    for row in view.get("rows") or []:
        if str(row.get("row_id") or "") != str(row_id):
            continue
        fields = row.get("fields") or {}
        return {
            "document_id": document_id,
            "filename": filename or view.get("filename"),
            "row_id": row.get("row_id"),
            "supplier": view.get("supplier_display_name"),
            "supplier_status": view.get("supplier_status"),
            "product_name": (fields.get("product_name") or {}).get("value"),
            "color": (fields.get("color") or {}).get("value"),
            "size": (fields.get("size") or {}).get("value"),
            "quantity": (fields.get("quantity") or {}).get("value"),
            "row_type": row.get("row_type") or "unknown",
            "confirmed": bool(row.get("confirmed")),
            "auto_confirmable": bool(row.get("auto_confirmable")),
            "auto_accepted": bool(row.get("auto_accepted")),
            "decision": row.get("decision"),
            "review_required": bool(row.get("review_required")),
            "raw_texts": row.get("raw_texts") or [],
            "combined_text": row.get("combined_text") or "",
            "misong_markers": list(row.get("misong_markers") or []),
            "circled_receive": row.get("circled_receive"),
        }
    return None
