"""Product-code extract / normalize for janggi ↔ order matching.

Keeps raw OCR text and normalized code. Does not invent codes from bare
quantities or prices — letter+digit (or parenthesized) patterns preferred,
and callers should confirm the code exists on the supplier's order sheet.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from .product_field_memory import MemoryPath, _norm


BackendPath = Path(__file__).resolve().parents[1]
CodeLinksPath = MemoryPath / "product-code-links.json"

# Prefer letter+digits (LE-2326, BS2325). Digits-only allowed for whole/paren/slash-head.
_CODE_LETTER = re.compile(r"[A-Za-z]{1,8}[\s\-]?[0-9]{2,6}(?:[\s\-]?[0-9]{1,4})?[A-Za-z]?", re.IGNORECASE)
_CODE_PAREN_ANY = re.compile(r"\(([A-Za-z0-9][A-Za-z0-9\s\-]{1,20})\)")
_CODE_SLASH_HEAD = re.compile(r"^[※\*＊]?\s*([0-9]{3,6}(?:-[0-9]{1,3})?|[A-Za-z]{1,8}-?[0-9]{2,6}[A-Za-z0-9\-]*)\s*/")
_MONEY = re.compile(r"\d{1,3}(?:,\d{3})+(?:\s*원)?")
# Reject pure years / money-like fragments when used alone.
_BAN_BARE = frozenset({"2024", "2025", "2026", "000", "00"})
# Size letter F/S/M/L glued to price start → not a product code.
_FALSE_SIZE_PRICE = re.compile(r"^F\d{1,3}$")
_FALSE_FREE = re.compile(r"^FREE\d+$")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def normalize_product_code(value: Any) -> str:
    """Uppercase alnum only — LE-2326 / LE 2326 / le2326 → LE2326."""
    text = "" if value is None else str(value)
    text = text.upper().strip()
    text = text.lstrip("※*＊").strip()
    text = re.sub(r"[^A-Z0-9]+", "", text)
    return text


def _strip_noise_for_codes(text: str) -> str:
    """Remove money amounts so 17,000 is not glued into F17 / OPSF17000."""
    cleaned = _MONEY.sub(" ", text)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def _is_false_code(normalized: str, *, source: str) -> bool:
    if normalized in _BAN_BARE:
        return True
    if _FALSE_SIZE_PRICE.match(normalized):
        return True
    if _FALSE_FREE.match(normalized):
        return True
    # Glued product+size+price fragments (OPSF17000117000).
    if len(normalized) >= 10 and "000" in normalized:
        return True
    # Lone size letters with tiny digit tails from inline scrape.
    if source == "inline_letter" and re.fullmatch(r"[SMLX]{1,3}\d{1,3}", normalized):
        return True
    return False


def extract_product_codes(text: Any) -> list[dict[str, Any]]:
    """Extract code candidates from OCR / order product name.

    Returns list of {raw, normalized, confidence, source}.
    confidence: high (paren / whole), medium (inline / slash-head),
    low (paren digits-only).
    """
    raw_text = "" if text is None else str(text).strip()
    if not raw_text:
        return []
    work = _strip_noise_for_codes(raw_text)

    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(raw: str, *, confidence: str, source: str) -> None:
        normalized = normalize_product_code(raw)
        if not normalized or len(normalized) < 3:
            return
        if _is_false_code(normalized, source=source):
            return
        if not re.search(r"\d", normalized):
            return
        if normalized in seen:
            return
        has_letter = bool(re.search(r"[A-Z]", normalized))
        digit_sources = {"paren_digit", "whole_digit", "slash_digit"}
        if not has_letter and source not in digit_sources:
            return
        seen.add(normalized)
        found.append(
            {
                "raw": raw.strip(),
                "normalized": normalized,
                "confidence": confidence,
                "source": source,
            }
        )

    for match in _CODE_PAREN_ANY.finditer(work):
        inner = match.group(1).strip()
        if _CODE_LETTER.fullmatch(inner.replace(" ", "")) or _CODE_LETTER.fullmatch(inner):
            _add(inner, confidence="high", source="paren_letter")
        elif re.fullmatch(r"[0-9]{3,6}(?:-[0-9]{1,3})?", inner.replace(" ", "")):
            _add(inner, confidence="low", source="paren_digit")
        else:
            for sub in _CODE_LETTER.finditer(inner):
                _add(sub.group(0), confidence="high", source="paren_letter")

    slash = _CODE_SLASH_HEAD.match(work)
    if slash:
        head = slash.group(1)
        if re.search(r"[A-Za-z]", head):
            _add(head, confidence="medium", source="slash_letter")
        else:
            _add(head, confidence="medium", source="slash_digit")

    for match in _CODE_LETTER.finditer(work):
        _add(match.group(0), confidence="medium", source="inline_letter")

    # Whole-string letter+digit code (LE2326) or digit-only (1605, 1910-1).
    whole_raw = raw_text.strip().lstrip("※*＊").strip()
    whole = normalize_product_code(whole_raw)
    if whole and re.fullmatch(r"[A-Z]+\d+[A-Z0-9]*", whole):
        _add(whole_raw, confidence="high", source="whole")
    elif whole and re.fullmatch(r"\d{3,6}", whole):
        _add(whole_raw, confidence="high", source="whole_digit")
    elif re.fullmatch(r"[0-9]{3,6}-[0-9]{1,3}", whole_raw.replace(" ", "")):
        _add(whole_raw, confidence="high", source="whole_digit")

    rank = {"high": 0, "medium": 1, "low": 2}
    found.sort(key=lambda item: (rank.get(item["confidence"], 9), -len(item["normalized"])))
    return found


def primary_product_code(text: Any) -> dict[str, Any] | None:
    codes = extract_product_codes(text)
    return codes[0] if codes else None


def _digit_core(normalized: str) -> str | None:
    """Letter-prefix codes (BS2325, DK047) → digit core when unambiguous."""
    if not normalized:
        return None
    match = re.fullmatch(r"[A-Z]+(\d{3,6})", normalized)
    if not match:
        return None
    return match.group(1)


def codes_equivalent(left: Any, right: Any) -> bool:
    a = normalize_product_code(left)
    b = normalize_product_code(right)
    if not a or not b:
        return False
    if a == b:
        return True
    # BS2325 ↔ 2325 / DK047 ↔ 047 when one side is digits-only order name.
    core_a = _digit_core(a)
    core_b = _digit_core(b)
    if core_a and core_a == b:
        return True
    if core_b and core_b == a:
        return True
    return False


def codes_share_match(ocr_codes: set[str] | list[str], order_codes: set[str] | list[str]) -> bool:
    """True if any OCR code equals or digit-core-matches any order code."""
    left = {normalize_product_code(c) for c in ocr_codes if normalize_product_code(c)}
    right = {normalize_product_code(c) for c in order_codes if normalize_product_code(c)}
    if not left or not right:
        return False
    for a in left:
        for b in right:
            if codes_equivalent(a, b):
                return True
    return False


def product_codes_for_texts(*texts: Any) -> set[str]:
    out: set[str] = set()
    for text in texts:
        for item in extract_product_codes(text):
            out.add(item["normalized"])
    return out


def load_product_code_links() -> dict[str, Any]:
    if CodeLinksPath.is_file():
        return json.loads(CodeLinksPath.read_text(encoding="utf-8"))
    return {"version": 1, "updated_at": None, "links": []}


def _save_product_code_links(payload: dict[str, Any]) -> dict[str, Any]:
    payload["updated_at"] = _now()
    CodeLinksPath.parent.mkdir(parents=True, exist_ok=True)
    temporary = CodeLinksPath.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(CodeLinksPath)
    return payload


def lookup_product_code_link(
    *,
    supplier: str | None,
    ocr_code: str | None,
) -> dict[str, Any] | None:
    supplier_n = _norm(supplier)
    code_n = normalize_product_code(ocr_code)
    if not supplier_n or not code_n:
        return None
    hits = [
        link
        for link in load_product_code_links().get("links") or []
        if _norm(link.get("supplier")) == supplier_n
        and normalize_product_code(link.get("ocr_code")) == code_n
    ]
    if len(hits) == 1:
        return hits[0]
    return None


def upsert_product_code_link(
    *,
    supplier: str | None,
    ocr_code: str | None,
    order_product_name: str | None,
    ocr_product_name: str | None = None,
) -> dict[str, Any]:
    """Store supplier-scoped OCR code → order product name (no cross-supplier)."""
    supplier_n = str(supplier or "").strip()
    code_n = normalize_product_code(ocr_code)
    order_name = str(order_product_name or "").strip()
    if not supplier_n or not code_n or not order_name:
        return {"status": "skipped", "reason": "incomplete"}
    store = load_product_code_links()
    links = list(store.get("links") or [])
    existing = next(
        (
            link
            for link in links
            if _norm(link.get("supplier")) == _norm(supplier_n)
            and normalize_product_code(link.get("ocr_code")) == code_n
        ),
        None,
    )
    if existing:
        if str(existing.get("order_product_name") or "") != order_name:
            return {"status": "conflict", "existing": existing, "proposed": order_name}
        existing["use_count"] = int(existing.get("use_count") or 0) + 1
        existing["updated_at"] = _now()
        if ocr_product_name:
            existing["ocr_product_name_sample"] = ocr_product_name
        store["links"] = links
        _save_product_code_links(store)
        return {"status": "reused", "link": existing}

    link = {
        "id": str(uuid.uuid4()),
        "supplier": supplier_n,
        "ocr_code": code_n,
        "order_product_name": order_name,
        "ocr_product_name_sample": ocr_product_name,
        "created_at": _now(),
        "updated_at": _now(),
        "use_count": 1,
    }
    links.append(link)
    store["links"] = links
    _save_product_code_links(store)
    return {"status": "saved", "link": link}


def filter_codes_present_in_order(
    codes: list[dict[str, Any]],
    order_product_names: list[str],
) -> list[dict[str, Any]]:
    """Keep only codes that appear on at least one order product name.

    Also accepts letter-prefix OCR codes whose digit core equals an order
    code (BS2325 ↔ order name 2325). Does not invent or repair damaged codes.
    """
    order_codes: set[str] = set()
    for name in order_product_names:
        order_codes |= product_codes_for_texts(name)
        # Whole order name as code (LE2326 alone).
        whole = normalize_product_code(name)
        if whole:
            order_codes.add(whole)

    kept: list[dict[str, Any]] = []
    for item in codes:
        norm = item["normalized"]
        if norm in order_codes:
            kept.append(item)
            continue
        core = _digit_core(norm)
        if core and core in order_codes:
            kept.append({**item, "normalized": core, "matched_via": "digit_core"})
    return kept
