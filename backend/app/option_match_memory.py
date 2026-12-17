"""Option mapping memory + similarity suggestions (Local-first).

Stored alongside product-field-memory so learning data stays in one place.
Rules are scoped by supplier + normalized product + option kind + janggi value.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Literal

from difflib import SequenceMatcher

from .color_aliases import color_match_key, resolve_color
from .order_excel import get_order_workbook
from .product_code import (
    normalize_product_code,
    primary_product_code,
    product_codes_for_texts,
)
from .product_field_memory import MemoryPath, _norm, load_memory_store, _save_memory_store
from .product_name_links import lookup_product_name_link
from .supplier_alias import load_alias_store, suppliers_equivalent

_STYLE_CODE = re.compile(r"[A-Za-z]+\d[\w-]*|\d{3,}")
_PAREN = re.compile(r"\(([^)]+)\)")


def _split_option(option: str | None) -> tuple[str | None, str | None]:
    if not option:
        return None, None
    parts = [part.strip() for part in str(option).split("/") if part.strip()]
    if not parts:
        return None, None
    if len(parts) == 1:
        return parts[0], None
    return parts[0], parts[-1]


def _product_name_score(left: Any, right: Any) -> float:
    """Align with order_match apparel normalization (ops≈원피스, containment)."""
    from .order_match import product_name_score

    return product_name_score(left, right)


OptionKind = Literal["color", "size"]
BackendPath = Path(__file__).resolve().parents[1]
RulesPath = MemoryPath / "option-rules.json"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _rule_key(
    *,
    supplier: str | None,
    product_name: str | None,
    kind: OptionKind,
    janggi_value: str | None,
) -> str:
    return f"{_norm(supplier)}::{_norm(product_name)}::{kind}::{_norm(janggi_value)}"


def load_option_rules() -> dict[str, Any]:
    if RulesPath.is_file():
        return json.loads(RulesPath.read_text(encoding="utf-8"))
    store = load_memory_store()
    rules = store.get("option_rules")
    if isinstance(rules, list):
        return {"version": 1, "updated_at": store.get("updated_at"), "rules": rules}
    return {"version": 1, "updated_at": None, "rules": []}


def _save_option_rules(payload: dict[str, Any]) -> dict[str, Any]:
    payload["updated_at"] = _now()
    RulesPath.parent.mkdir(parents=True, exist_ok=True)
    temporary = RulesPath.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(RulesPath)
    store = load_memory_store()
    store["option_rules"] = list(payload.get("rules") or [])
    _save_memory_store(store)
    return payload


def _product_lookup_tokens(product_name: str | None) -> set[str]:
    """Normalized full name + style codes (e.g. LE2326) for scoped rule matching."""
    text = str(product_name or "").strip()
    tokens: set[str] = set()
    full = _norm(text)
    if full:
        tokens.add(full)
    for match in _STYLE_CODE.finditer(text):
        code = _norm(match.group(0))
        if code:
            tokens.add(code)
    for match in _PAREN.finditer(text):
        inner = _norm(match.group(1))
        if inner:
            tokens.add(inner)
    return tokens


def lookup_option_rule(
    *,
    supplier: str | None,
    product_name: str | None,
    kind: OptionKind,
    janggi_value: str | None,
) -> dict[str, Any] | None:
    """Find a saved option rule.

    Scope is always supplier + janggi_value (+ kind). Product matching allows:
    1) exact normalized product key
    2) shared style code (LE2326 inside longer OCR name)
    3) high product-name similarity (>=0.88)

    Never crosses suppliers. Ambiguous multi-hits return None (safe).
    """
    if not _norm(supplier) or not _norm(product_name) or not _norm(janggi_value):
        return None
    key = _rule_key(
        supplier=supplier,
        product_name=product_name,
        kind=kind,
        janggi_value=janggi_value,
    )
    rules = list(load_option_rules().get("rules") or [])
    for rule in rules:
        if rule.get("key") == key:
            return rule

    supplier_n = _norm(supplier)
    value_n = _norm(janggi_value)
    query_tokens = _product_lookup_tokens(product_name)
    soft_hits: list[dict[str, Any]] = []
    for rule in rules:
        if _norm(rule.get("supplier")) != supplier_n:
            continue
        if str(rule.get("kind") or "") != kind:
            continue
        if _norm(rule.get("janggi_value")) != value_n:
            continue
        rule_tokens = _product_lookup_tokens(rule.get("product_name"))
        if query_tokens & rule_tokens:
            soft_hits.append(rule)
            continue
        # Style code stored as short product (LE2326) inside longer OCR name.
        query_full = _norm(product_name)
        if query_full and any(
            len(token) >= 3 and token in query_full for token in rule_tokens
        ):
            soft_hits.append(rule)
            continue
        if _product_name_score(product_name, rule.get("product_name")) >= 0.88:
            soft_hits.append(rule)
    if len(soft_hits) == 1:
        return soft_hits[0]
    return None


def upsert_option_rule(
    *,
    supplier: str | None,
    product_name: str | None,
    kind: OptionKind,
    janggi_value: str | None,
    order_value: str | None,
    conflict_mode: Literal["keep", "replace"] = "keep",
) -> dict[str, Any]:
    if not supplier or not product_name or not janggi_value or not order_value:
        return {"status": "skipped", "reason": "incomplete_rule"}
    key = _rule_key(
        supplier=supplier,
        product_name=product_name,
        kind=kind,
        janggi_value=janggi_value,
    )
    store = load_option_rules()
    rules = list(store.get("rules") or [])
    existing = next((rule for rule in rules if rule.get("key") == key), None)
    if existing and str(existing.get("order_value") or "") != str(order_value):
        if conflict_mode != "replace":
            return {
                "status": "conflict",
                "existing": existing,
                "proposed_order_value": order_value,
            }
        existing["order_value"] = order_value
        existing["updated_at"] = _now()
        existing["use_count"] = int(existing.get("use_count") or 0)
        store["rules"] = rules
        _save_option_rules(store)
        return {"status": "replaced", "rule": existing}

    if existing:
        existing["use_count"] = int(existing.get("use_count") or 0) + 1
        existing["updated_at"] = _now()
        store["rules"] = rules
        _save_option_rules(store)
        return {"status": "reused", "rule": existing}

    rule = {
        "id": str(uuid.uuid4()),
        "key": key,
        "supplier": supplier,
        "product_name": product_name,
        "kind": kind,
        "janggi_value": janggi_value,
        "order_value": order_value,
        "created_at": _now(),
        "updated_at": _now(),
        "use_count": 1,
    }
    rules.append(rule)
    store["rules"] = rules
    _save_option_rules(store)
    return {"status": "saved", "rule": rule}


def option_similarity(left: Any, right: Any, *, kind: OptionKind) -> tuple[float, str]:
    left_text = "" if left is None else str(left).strip()
    right_text = "" if right is None else str(right).strip()
    if not left_text or not right_text:
        return 0.0, "값 없음"

    if kind == "color":
        left_key = color_match_key(left_text)
        right_key = color_match_key(right_text)
        left_canon = resolve_color(left_text)
        right_canon = resolve_color(right_text)
        if left_key and right_key and left_key == right_key:
            return 1.0, "색상 동일(정규화)"
        if left_canon and right_canon and left_canon == right_canon:
            return 0.96, "색상 동의어"
        # containment: 파스텔퍼플 ↔ 퍼플
        if left_key in right_key or right_key in left_key:
            return 0.88, "색상 유사(포함)"
        # shared korean stem length >= 2
        for size in range(min(len(left_key), len(right_key), 4), 1, -1):
            if left_key[-size:] == right_key[-size:] or left_key[:size] == right_key[:size]:
                return 0.72, "색상 유사(부분)"
        return 0.15, "색상 불일치"

    # size
    left_n = _norm(left_text)
    right_n = _norm(right_text)
    if left_n == right_n:
        return 1.0, "사이즈 동일"
    aliases = {
        "f": "free",
        "free": "free",
        "프리": "free",
        "프리사이즈": "free",
        "onesize": "free",
        "os": "free",
    }
    if aliases.get(left_n, left_n) == aliases.get(right_n, right_n):
        return 0.95, "사이즈 동의어"
    if left_n in right_n or right_n in left_n:
        return 0.8, "사이즈 유사"
    return 0.1, "사이즈 불일치"


def suggest_order_option_candidates(
    *,
    order_id: str,
    supplier: str | None,
    product_name: str | None,
    color: str | None,
    size: str | None,
    limit: int = 8,
    browse_all: bool = False,
    search: str | None = None,
    any_supplier: bool = False,
    supplier_scope: str | None = None,
) -> dict[str, Any]:
    """Suggest order options for one janggi row.

    Default: same supplier only. With any_supplier / supplier_scope=all|other,
    search across the whole order workbook (still no auto-link).
    """
    order = get_order_workbook(order_id)
    alias_store = load_alias_store()
    remembered_color = lookup_option_rule(
        supplier=supplier,
        product_name=product_name,
        kind="color",
        janggi_value=color,
    )
    remembered_size = lookup_option_rule(
        supplier=supplier,
        product_name=product_name,
        kind="size",
        janggi_value=size,
    )
    search_norm = _norm(search) if search else ""
    scope = supplier_scope or ("all" if any_supplier else "current")

    supplier_rows: list[dict[str, Any]] = []
    for row in order.get("rows") or []:
        row_supplier = row.get("supplier")
        if scope == "current":
            if not suppliers_equivalent(supplier, row_supplier, alias_store):
                continue
        elif scope == "other":
            if suppliers_equivalent(supplier, row_supplier, alias_store):
                continue
        # scope == "all": keep every row
        supplier_rows.append(row)

    query_code = primary_product_code(product_name)
    query_codes = product_codes_for_texts(product_name)
    if query_code:
        query_codes.add(str(query_code.get("normalized") or ""))

    def _score_row(row: dict[str, Any], *, name_floor: float) -> dict[str, Any] | None:
        name_score = _product_name_score(product_name, row.get("product_name"))
        order_codes = product_codes_for_texts(row.get("product_name"))
        whole = normalize_product_code(row.get("product_name"))
        if whole:
            order_codes.add(whole)
        shared = query_codes & order_codes
        code_hit = bool(shared)
        if code_hit:
            name_score = max(name_score, 0.95)
        if name_score < name_floor and not code_hit and not browse_all and not search_norm:
            return None
        if search_norm:
            hay = _norm(
                f"{row.get('product_name') or ''} {row.get('option') or ''} {row.get('barcode') or ''}"
            )
            if search_norm not in hay and _product_name_score(search, row.get("product_name")) < 0.55:
                if not code_hit:
                    return None
        order_color, order_size = _split_option(row.get("option"))
        color_score, color_reason = option_similarity(color, order_color, kind="color")
        size_score, size_reason = option_similarity(size, order_size, kind="size")
        remembered = False
        reasons = [f"상품명 {name_score:.0%}" if name_score else "거래처 후보"]
        if code_hit:
            reasons.insert(0, f"상품코드 일치({next(iter(shared))})")
        if remembered_color and str(remembered_color.get("order_value")) == str(order_color or ""):
            color_score = max(color_score, 0.99)
            reasons.append("저장 규칙(색상)")
            remembered = True
        else:
            reasons.append(color_reason)
        if remembered_size and str(remembered_size.get("order_value")) == str(order_size or ""):
            size_score = max(size_score, 0.99)
            reasons.append("저장 규칙(사이즈)")
            remembered = True
        else:
            reasons.append(size_reason)
        if browse_all and name_score < 0.75 and not code_hit:
            reasons.append("거래처 전체 후보")
        score = round(name_score * 0.45 + color_score * 0.35 + size_score * 0.20, 4)
        if code_hit:
            score = max(score, 0.9)
        return {
            "excel_row": row.get("excel_row"),
            "barcode": row.get("barcode"),
            "supplier": row.get("supplier"),
            "product_name": row.get("product_name"),
            "option": row.get("option"),
            "order_color": order_color,
            "order_size": order_size,
            "order_qty": row.get("order_qty"),
            "score": score,
            "name_score": round(name_score, 4),
            "color_score": round(color_score, 4),
            "size_score": round(size_score, 4),
            "reasons": reasons,
            "remembered_rule": remembered,
            "product_code_match": code_hit,
            "matched_product_code": next(iter(shared)) if shared else None,
        }

    similar: list[dict[str, Any]] = []
    for row in supplier_rows:
        scored = _score_row(row, name_floor=0.55)
        if scored is not None and (scored["name_score"] >= 0.55 or scored.get("product_code_match")):
            similar.append(scored)
    similar.sort(
        key=lambda item: (
            bool(item.get("product_code_match")),
            item["remembered_rule"],
            item["score"],
        ),
        reverse=True,
    )

    mode = "similar"
    candidates = similar
    if browse_all or not similar or (search_norm and browse_all):
        mode = "supplier_catalog" if (browse_all or not similar) else "similar"
        catalog: list[dict[str, Any]] = []
        for row in supplier_rows:
            scored = _score_row(row, name_floor=0.0)
            if scored is not None:
                catalog.append(scored)
        catalog.sort(
            key=lambda item: (
                bool(item.get("product_code_match")),
                item["remembered_rule"],
                item["score"],
            ),
            reverse=True,
        )
        if browse_all or not similar:
            candidates = catalog
            mode = "supplier_catalog"

    max_limit = 200 if mode == "supplier_catalog" else 20
    return {
        "order_id": order_id,
        "mode": mode,
        "supplier_row_count": len(supplier_rows),
        "query": {
            "supplier": supplier,
            "product_name": product_name,
            "color": color,
            "size": size,
            "search": search,
            "browse_all": browse_all,
            "any_supplier": any_supplier or scope != "current",
            "supplier_scope": scope,
            "product_code": (query_code or {}).get("normalized"),
            "product_code_raw": (query_code or {}).get("raw"),
        },
        "remembered": {
            "color": remembered_color,
            "size": remembered_size,
        },
        "candidates": candidates[: max(1, min(limit if not browse_all else max_limit, max_limit))],
    }


def apply_remembered_option_to_ocr(
    *,
    supplier: str | None,
    product_name: str | None,
    color: Any,
    size: Any,
) -> tuple[Any, Any, list[str]]:
    """Return possibly rewritten color/size from saved rules (for matching only)."""
    notes: list[str] = []
    next_color, next_size = color, size
    lookup_names = [product_name]
    name_link = lookup_product_name_link(
        supplier=supplier, ocr_product_name=product_name
    )
    if name_link and name_link.get("order_product_name"):
        linked = str(name_link.get("order_product_name"))
        if linked not in lookup_names:
            lookup_names.append(linked)

    color_rule = None
    for lookup_name in lookup_names:
        color_rule = lookup_option_rule(
            supplier=supplier,
            product_name=lookup_name,
            kind="color",
            janggi_value=None if color is None else str(color),
        )
        if color_rule:
            break
    if color_rule and color_rule.get("order_value"):
        next_color = color_rule["order_value"]
        notes.append("applied_remembered_color_rule")
    size_rule = None
    for lookup_name in lookup_names:
        size_rule = lookup_option_rule(
            supplier=supplier,
            product_name=lookup_name,
            kind="size",
            janggi_value=None if size is None else str(size),
        )
        if size_rule:
            break
    if size_rule and size_rule.get("order_value"):
        next_size = size_rule["order_value"]
        notes.append("applied_remembered_size_rule")
    return next_color, next_size, notes
