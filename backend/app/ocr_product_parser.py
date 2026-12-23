from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from copy import deepcopy
from numbers import Real
from typing import Any, Literal

from .color_aliases import normalize_color_key, resolve_color
from .option_text_repair import (
    looks_like_mangled_free_size,
    normalize_option_separators,
    repair_glued_option_text,
    repair_option_tokens,
)


FieldStatus = Literal["extracted", "uncertain", "missing"]

_MONEY_PATTERN = re.compile(r"-?\d{1,3}(?:,\d{3})+")
_INTEGER_PATTERN = re.compile(r"-?\d+")
_SIZE_PATTERN = re.compile(
    r"(?:FREE|ONE\s*SIZE|OS|F|XS|S|M|L|XL|[2-9]XL|(?:44|55|66|77|88))",
    re.IGNORECASE,
)
_PRODUCT_TEXT_PATTERN = re.compile(r"[A-Za-z가-힣]")
_MISONG_PREFIX = re.compile(
    r"^(?:※|＊|\*|m\s*\+|m\s*[-–—]|미송\s*[-:]?)\s*",
    re.IGNORECASE,
)
# Style code then marker: "8184 M+ 보카시ops". Do not strip a bare * inside a name.
_MISONG_INLINE = re.compile(
    r"(?:^|\s)(※|＊|m\s*\+|m\s*[-–—])(?=\s|$)",
    re.IGNORECASE,
)
_DATE_TAIL = re.compile(
    r"(?:^|\s)(?:\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{2}[-./]\d{1,2}[-./]\d{2,4})\s*$"
)
# Quantity cells only: optional checkmark, small integer, optional date. Never product names.
# Date year may be OCR-garbled (2026 → 026), so allow 2–4 digit first segment.
_QTY_CELL = re.compile(
    r"^[√✓✔☑☒×xX\s]*(-?\d{1,3})"
    r"(?:\s+(?:\d{2,4}[-./]\d{1,2}[-./]\d{2,4}))?"
    r"\s*$"
)
_STYLE_CODE_ONLY = re.compile(r"^\d{2,6}$")
_MONEY_NOISE_MAP = str.maketrans(
    {
        "O": "0",
        "o": "0",
        "Q": "0",
        "q": "0",
        "D": "0",
        # 재미주 등: 20,0p0 / 20,0P0 → 20,000 (0이 p로 읽힘)
        "P": "0",
        "p": "0",
        "S": "5",
        "s": "5",
        "B": "8",
        # Trailing OCR litter on prices: 24,0i / 24,0u / 15,0O / 68,00d
        "i": "",
        "I": "",
        "l": "",
        "|": "",
        "u": "",
        "U": "",
        "d": "0",
        "(": "",
        ")": "",
    }
)


def parse_product_row_candidate(
    row_candidate: Mapping[str, Any],
    *,
    order_option_rows: list[dict[str, Any]] | None = None,
    remembered_color: str | None = None,
) -> dict[str, Any]:
    """Extract conservative field candidates without changing OCR row data.

    Values are parsed from OCR text and geometry only. Even when all four
    fields are extracted, the result remains review-required because this
    function does not verify OCR accuracy against the source image.
    """
    row_id, source_item_ids, raw_texts, items = _read_candidate(row_candidate)
    if row_candidate.get("is_product_row_candidate") is not True:
        raise ValueError("Only confirmed product-row candidates can be field-parsed.")

    # Option-only bands linked from an adjacent row (e.g. '다크브라문/F(1)')
    # must not be slash-merged into the product-name string.
    option_only_items = [item for item in items if _is_option_only_band_text(item["text"])]
    core_items = [item for item in items if not _is_option_only_band_text(item["text"])]
    if not core_items:
        core_items = list(items)
        option_only_items = []

    money_items = [item for item in core_items if _is_money_text(item["text"])]
    # Glued OCR boxes: "상품명16,000 1 16,000" — money tokens for qty only.
    # Keep them out of geometry gating so the name fragment is not dropped.
    glued_money_items: list[dict[str, Any]] = []
    for item in core_items:
        _name_part, money_tail = _split_glued_name_money(item["text"])
        if not money_tail:
            continue
        for token in re.findall(r"-?\d{1,3}(?:,\d{3})+", money_tail):
            glued_money_items.append({**item, "text": token, "x_center": None})
    product_items = _read_product_text_items(core_items, money_items)
    money_items = money_items + glued_money_items
    product_name, option_tokens, option_items, misong_markers = _parse_product_text(
        product_items
    )
    band_option_tokens, band_option_items = _tokens_from_option_only_bands(
        option_only_items
    )
    if band_option_tokens:
        option_tokens = list(option_tokens) + band_option_tokens
        option_items = list(option_items) + band_option_items
    product_name_field = _product_name_field(product_name, product_items)
    color_field, size_field, unassigned_options = _parse_options(
        option_tokens,
        option_items,
    )
    quantity_field = _parse_quantity(core_items, money_items)

    fields = {
        "product_name": product_name_field,
        "color": color_field,
        "size": size_field,
        "quantity": quantity_field,
    }
    option_split = _apply_option_text_repair(
        product_items=product_items,
        fields=fields,
        order_option_rows=order_option_rows,
        remembered_color=remembered_color,
    )
    review_reasons = list(row_candidate.get("review_reasons", []))
    for field_name, field in fields.items():
        review_reasons.extend(
            f"{field_name}_{reason}" for reason in field["reasons"]
        )
    if unassigned_options:
        review_reasons.append("option_tokens_not_assigned")
    if misong_markers:
        review_reasons.append("misong_marker_separated_from_product_name")
    if option_split and option_split.get("repaired"):
        review_reasons.extend(
            f"option_split_{reason}" for reason in (option_split.get("reasons") or [])
        )
    if option_split and option_split.get("confidence") == "low":
        review_reasons.append("option_split_ambiguous")
    review_reasons.append("field_values_not_verified_against_source")

    return {
        "row_id": row_id,
        "source_item_ids": deepcopy(source_item_ids),
        "raw_texts": deepcopy(raw_texts),
        "source_coordinates": deepcopy(row_candidate["source_coordinates"]),
        "fields": fields,
        "option_split": option_split,
        "unassigned_option_tokens": unassigned_options,
        "misong_markers": misong_markers,
        "review_required": True,
        "review_reasons": list(dict.fromkeys(review_reasons)),
    }


def _apply_option_text_repair(
    *,
    product_items: list[dict[str, Any]],
    fields: dict[str, Any],
    order_option_rows: list[dict[str, Any]] | None,
    remembered_color: str | None,
) -> dict[str, Any] | None:
    """Post-process glued separators into structured fields; never rewrite OCR boxes."""
    if not product_items:
        return None
    combined = " ".join(
        normalize_option_separators(item["text"]) for item in product_items
    ).strip()
    if not combined:
        return None

    name_value = (fields.get("product_name") or {}).get("value")
    color_value = (fields.get("color") or {}).get("value")
    size_value = (fields.get("size") or {}).get("value")
    needs_repair = False
    if name_value and color_value is None:
        needs_repair = True
    if color_value and size_value is None and re.search(
        r"(블랙|화이트|베이지|핑크|네이비|아이보리|크림|오트밀).*(F|S|M|L|XL|FREE)$",
        str(color_value).replace(" ", ""),
        re.I,
    ):
        needs_repair = True
    if any("／" in item["text"] for item in product_items):
        needs_repair = True
    if name_value and re.search(
        r"(블랙|화이트|베이지|핑크|네이비|아이보리|크림|오트밀|브라운|먹색)$",
        str(name_value).replace(" ", ""),
    ):
        needs_repair = True
    # Style code with glued BK: BS-2368XBK
    if name_value and re.search(r"(?i)(BK|BLACK|WH|BE|BL|NV)$", str(name_value).replace(" ", "")):
        needs_repair = True
    result = repair_glued_option_text(
        combined,
        order_option_rows=order_option_rows,
        remembered_color=remembered_color,
    )
    payload = result.as_dict()
    evidence = _evidence(product_items)

    color_status = (fields.get("color") or {}).get("status")
    already_complete = (
        name_value not in (None, "")
        and color_value not in (None, "")
        and color_status == "extracted"
        and (size_value not in (None, "") or result.size in (None, ""))
        and not needs_repair
    )
    if already_complete and not result.repaired:
        payload["method"] = payload.get("method") or "slash"
        return payload
    # Uncertain multi-token colors like "검 / 검베아회" must yield to a high-confidence
    # slash split (first token 검→블랙) so each janggi line keeps its own color.

    if result.confidence == "low" and not result.product_name and not result.color:
        return payload

    if result.product_name and (
        name_value != result.product_name
        or color_value in (None, "")
        or result.repaired
    ):
        status = "extracted" if result.confidence == "high" else "uncertain"
        reasons = list(result.reasons)
        if result.confidence != "high":
            reasons.append("option_split_needs_review")
        fields["product_name"] = _field(result.product_name, status, evidence, reasons)
    elif (
        not result.product_name
        and result.color
        and name_value
        and normalize_color_key(name_value) == normalize_color_key(result.color)
    ):
        # OCR was color[+size] only; name field incorrectly held the color token.
        fields["product_name"] = _field(
            None,
            "missing",
            evidence,
            ["name_was_color_token"],
        )

    if result.color and (
        color_value in (None, "")
        or result.repaired
        or str(color_value) != str(result.color)
    ):
        status = "extracted" if result.confidence == "high" else "uncertain"
        fields["color"] = _field(
            result.color,
            status,
            evidence,
            list(result.reasons) or ["option_split_color"],
        )

    if result.size and (size_value in (None, "") or result.repaired):
        status = "extracted" if result.confidence == "high" else "uncertain"
        fields["size"] = _field(
            result.size,
            status,
            evidence,
            list(result.reasons) or ["option_split_size"],
        )

    return payload


def _read_candidate(
    row_candidate: Mapping[str, Any],
) -> tuple[str, list[int], list[str], list[dict[str, Any]]]:
    row_id = row_candidate.get("row_id")
    if not isinstance(row_id, str) or not row_id:
        raise ValueError("Product row candidate must have a non-empty row_id.")

    source_item_ids = row_candidate.get("source_item_ids")
    raw_texts = row_candidate.get("raw_texts")
    source_coordinates = row_candidate.get("source_coordinates")
    if not isinstance(source_item_ids, list) or not isinstance(raw_texts, list):
        raise ValueError("Product row candidate must include item IDs and raw texts.")
    if not isinstance(source_coordinates, list):
        raise ValueError("Product row candidate must include source coordinates.")
    if len(source_item_ids) != len(raw_texts) or len(raw_texts) != len(source_coordinates):
        raise ValueError("Product row item IDs, texts, and coordinates must align.")

    seen_item_ids: set[int] = set()
    items: list[dict[str, Any]] = []
    for item_id, text, coordinate in zip(
        source_item_ids,
        raw_texts,
        source_coordinates,
        strict=True,
    ):
        if isinstance(item_id, bool) or not isinstance(item_id, int):
            raise ValueError("OCR item IDs must be integers.")
        if item_id in seen_item_ids:
            raise ValueError(f"Duplicate OCR item ID: {item_id}")
        seen_item_ids.add(item_id)
        if not isinstance(text, str):
            raise ValueError(f"OCR item {item_id} text must be a string.")
        if not isinstance(coordinate, Mapping) or coordinate.get("item_id") != item_id:
            raise ValueError(f"OCR item {item_id} coordinate reference does not match.")

        bbox = coordinate.get("bbox")
        items.append(
            {
                "item_id": item_id,
                "text": text,
                "bbox": deepcopy(bbox),
                "polygon": deepcopy(coordinate.get("polygon", [])),
                "x_center": _bbox_x_center(bbox),
            }
        )
    return row_id, source_item_ids, raw_texts, items


def _bbox_x_center(value: Any) -> float | None:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != 4:
        return None
    if any(
        isinstance(coordinate, bool) or not isinstance(coordinate, Real)
        for coordinate in value
    ):
        return None
    coordinates = [float(coordinate) for coordinate in value]
    if not all(math.isfinite(coordinate) for coordinate in coordinates):
        return None
    x1, _, x2, _ = coordinates
    if x2 <= x1:
        return None
    return (x1 + x2) / 2


def _is_money_text(text: str) -> bool:
    stripped = text.strip()
    if _MONEY_PATTERN.fullmatch(stripped):
        return True
    repaired = _repair_money_text(stripped)
    return repaired is not None


def _repair_money_text(text: str) -> str | None:
    stripped = text.strip()
    if not stripped or _DATE_TAIL.search(stripped):
        return None
    # 336, 000 / 24, 000 — comma + spaced thousands.
    stripped = re.sub(r",\s+", ",", stripped)
    stripped = re.sub(r"\s+,", ",", stripped)
    if _MONEY_PATTERN.fullmatch(stripped):
        return stripped
    # OCR often mangles commas/zeros: 12,qQ00 → 12,000 ; 24,0i → 24,0 ; 24,OU0 → 24,000
    candidate = stripped.translate(_MONEY_NOISE_MAP)
    candidate = re.sub(r"[^\d,\-]", "", candidate)
    if _MONEY_PATTERN.fullmatch(candidate):
        return candidate
    # Truncated thousands like 15,0 / 22,0 / 24,0i → keep as money marker.
    if re.fullmatch(r"-?\d{1,3},\d{1,2}", candidate) or re.fullmatch(
        r"-?\d{1,3},\d{1,2}", stripped
    ):
        return candidate if re.fullmatch(r"-?\d{1,3},\d{1,2}", candidate) else stripped
    # 157010 → 15,000 (thousands with OCR-inserted mid digit).
    digits = re.sub(r"[^\d\-]", "", candidate or stripped)
    m = re.fullmatch(r"-?(\d{2})(\d{4})", digits)
    if m and 10 <= int(m.group(1)) <= 99:
        tail = m.group(2)
        if tail == "0000" or re.fullmatch(r"[07]\d{3}", tail):
            return f"{m.group(1)},000"
    return None


def _money_amount(text: str) -> int | None:
    repaired = _repair_money_text(text.strip())
    if repaired is None:
        return None
    digits = repaired.replace(",", "")
    if not re.fullmatch(r"-?\d+", digits):
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def _pad_truncated_unit_to_total(unit: int, total: int) -> int | None:
    """Recover 24,0 → 24,000 when total clearly uses that unit price."""
    if unit == 0 or total == 0:
        return None
    # Prefer larger pads first so 240→24000 (qty 14) beats 240→2400 (qty 140).
    for scale in (1000, 100, 10):
        padded = abs(unit) * scale
        if padded > abs(total):
            continue
        if total % padded == 0:
            inferred = abs(total) // padded
            if 1 <= inferred <= 99:
                return padded if unit > 0 else -padded
    return None


_GLUED_NAME_MONEY = re.compile(
    r"^(.*[A-Za-z가-힣\)\]])(\d{1,3}(?:,\d{3})+.*)$"
)
_STYLE_COLOR_SUFFIX = re.compile(
    r"^(\d{3,6}|[A-Za-z]{1,4}-?\d{2,6})(BK|BK블랙|BLACK|WH|BE|BL|NV|GR|BR)$",
    re.IGNORECASE,
)


def _split_glued_name_money(text: str) -> tuple[str, str | None]:
    """Split '기모나그랑하렘세리16,000 7 112,000' into name + money tail."""
    match = _GLUED_NAME_MONEY.match(text.strip())
    if not match:
        return text, None
    name = match.group(1).strip()
    tail = match.group(2).strip()
    if len(name) < 2 or not _PRODUCT_TEXT_PATTERN.search(name):
        return text, None
    return name, tail


def _read_product_text_items(
    items: list[dict[str, Any]],
    money_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    money_centers = [
        item["x_center"] for item in money_items if item["x_center"] is not None
    ]
    left_money_center = min(money_centers) if money_centers else None
    # Expand glued name+price OCR boxes into a virtual name item.
    expanded: list[dict[str, Any]] = []
    for item in items:
        name_part, money_tail = _split_glued_name_money(item["text"])
        if money_tail is not None:
            expanded.append({**item, "text": name_part})
            continue
        expanded.append(item)

    product_items = [
        item
        for item in expanded
        if _PRODUCT_TEXT_PATTERN.search(item["text"])
        and not _is_money_text(item["text"])
        and (
            left_money_center is None
            or item["x_center"] is None
            or item["x_center"] < left_money_center
            or "/" in item["text"]
        )
    ]
    # Drop leading pure style codes when a richer product token exists.
    has_named = any(
        not _STYLE_CODE_ONLY.fullmatch(item["text"].strip())
        and not _STYLE_COLOR_SUFFIX.fullmatch(item["text"].strip())
        for item in product_items
    )
    if has_named:
        product_items = [
            item
            for item in product_items
            if not _STYLE_CODE_ONLY.fullmatch(item["text"].strip())
        ]
    return sorted(
        product_items,
        key=lambda item: (
            item["bbox"][0] if _bbox_x_center(item["bbox"]) is not None else math.inf,
            item["item_id"],
        ),
    )


def _strip_misong_prefix(text: str) -> tuple[str, list[str]]:
    markers: list[str] = []
    current = text.strip()
    while current:
        match = _MISONG_PREFIX.match(current)
        if not match:
            break
        markers.append(match.group(0).strip())
        current = current[match.end() :].strip()
    # "8184 M+ 보카시ops/아어/F" — marker sits after the style code, not at the start.
    inline = list(_MISONG_INLINE.finditer(current))
    if inline:
        for match in inline:
            markers.append(match.group(1).strip())
        current = _MISONG_INLINE.sub(" ", current)
        current = re.sub(r"\s+", " ", current).strip()
    return current, markers


_PAREN_OPTION = re.compile(r"\(([^)]+)\)\s*$")
_TRAILING_SIZE = re.compile(
    r"[\s/\-]*(FREE|ONE\s*SIZE|OS|F|XS|S|M|L|XL|[2-9]XL|44|55|66|77|88)\s*$",
    re.IGNORECASE,
)


def _parse_product_text(
    product_items: list[dict[str, Any]],
) -> tuple[str, list[str], list[dict[str, Any]], list[str]]:
    if not product_items:
        return "", [], [], []

    combined_text = " ".join(
        normalize_option_separators(item["text"]) for item in product_items
    ).strip()
    cleaned, markers = _strip_misong_prefix(combined_text)

    option_items: list[dict[str, Any]] = []
    if "/" in cleaned:
        segments = cleaned.split("/")
        slash_seen = False
        for item in product_items:
            if "/" in normalize_option_separators(item["text"]):
                slash_seen = True
            if slash_seen:
                option_items.append(item)
        product_name = segments[0].strip()
        product_name, name_markers = _strip_misong_prefix(product_name)
        markers = list(dict.fromkeys(markers + name_markers))
        option_tokens = [segment.strip() for segment in segments[1:] if segment.strip()]
        option_tokens, _token_reasons = repair_option_tokens(option_tokens)
        return product_name, option_tokens, option_items, markers

    # Slash-less lines: peel trailing "(color)" / size tokens / known color words.
    product_name = cleaned
    option_tokens: list[str] = []
    glued_name, _glued_tail = _split_glued_name_money(product_name)
    if glued_name != product_name:
        product_name = glued_name
    paren = _PAREN_OPTION.search(product_name)
    if paren:
        option_tokens.append(paren.group(1).strip())
        product_name = product_name[: paren.start()].strip()
    size_match = _TRAILING_SIZE.search(product_name)
    if size_match:
        option_tokens.append(size_match.group(1).strip())
        product_name = product_name[: size_match.start()].strip()
    # Style code + color suffix without slash: 3933BK / 1547BE
    style_color = _STYLE_COLOR_SUFFIX.fullmatch(product_name.replace(" ", ""))
    if style_color:
        product_name = style_color.group(1)
        option_tokens.insert(0, style_color.group(2))
    # Trailing known color word after space (e.g. "원피스 블랙").
    parts = product_name.rsplit(" ", 1)
    if len(parts) == 2:
        maybe_color = resolve_color(parts[1])
        if maybe_color:
            option_tokens.insert(0, parts[1].strip())
            product_name = parts[0].strip()
    product_name, name_markers = _strip_misong_prefix(product_name)
    markers = list(dict.fromkeys(markers + name_markers))
    if option_tokens:
        option_items = list(product_items)
    return product_name, option_tokens, option_items, markers


def _product_name_field(
    value: str,
    product_items: list[dict[str, Any]],
) -> dict[str, Any]:
    if not value:
        return _field(None, "missing", [], ["not_found_in_ocr_text"])
    # Multiple OCR boxes where only one carries name/options is still clear print.
    named_items = [
        item
        for item in product_items
        if _PRODUCT_TEXT_PATTERN.search(item["text"])
        and not _STYLE_CODE_ONLY.fullmatch(item["text"].strip())
    ]
    if len(named_items) > 1 and not any("/" in item["text"] for item in named_items):
        return _field(
            value,
            "uncertain",
            _evidence(product_items),
            ["product_name_spans_multiple_items"],
        )
    if len(named_items) > 1 and any("/" in item["text"] for item in named_items):
        # Fragments before the slash item (e.g. 린넨 + 원피스/beige) stay reviewable.
        pre_slash = [
            item for item in named_items if "/" not in item["text"]
        ]
        if pre_slash and any(
            _PRODUCT_TEXT_PATTERN.search(item["text"]) for item in pre_slash
        ):
            return _field(
                value,
                "uncertain",
                _evidence(product_items),
                ["product_name_spans_multiple_items"],
            )
    if not any("/" in item["text"] for item in product_items):
        # Slash is common but not required on many janggi layouts.
        return _field(
            value,
            "extracted",
            _evidence(product_items),
            ["option_separator_slash_optional"],
        )
    return _field(value, "extracted", _evidence(product_items), [])


def _is_option_only_band_text(text: str) -> bool:
    """True for adjacent option bands like '다크브라문/F(1)' or '블랙/F'."""
    from .ocr_product_rows import _text_role

    return _text_role(text) == "option_like"


def _tokens_from_option_only_bands(
    option_only_items: list[dict[str, Any]],
) -> tuple[list[str], list[dict[str, Any]]]:
    tokens: list[str] = []
    used: list[dict[str, Any]] = []
    for item in option_only_items:
        cleaned = item["text"].strip()
        if not cleaned:
            continue
        used.append(item)
        if "/" in cleaned:
            tokens.extend(
                _normalize_option_token(part)
                for part in cleaned.split("/")
                if part.strip()
            )
        else:
            tokens.append(_normalize_option_token(cleaned))
    return [token for token in tokens if token], used


def _normalize_option_token(token: str) -> str:
    """Normalize 'F(1)' → 'F' so size patterns match; keep color words intact."""
    cleaned = token.strip()
    # Size with trailing print qty mark: F(1), FREE(2)
    size_qty = re.fullmatch(
        r"(FREE|ONE\s*SIZE|OS|F|XS|S|M|L|XL|[2-9]XL|44|55|66|77|88)\s*\(\d{1,3}\)",
        cleaned,
        flags=re.IGNORECASE,
    )
    if size_qty:
        return size_qty.group(1).strip()
    # Color with trailing (n) print mark: 다크브라문(1) — rare; strip only if color resolves.
    paren = re.fullmatch(r"(.+?)\s*\(\d{1,3}\)", cleaned)
    if paren and resolve_color(paren.group(1).strip()):
        return paren.group(1).strip()
    return cleaned


def _parse_options(
    option_tokens: list[str],
    option_items: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    color_options: list[str] = []
    size_options: list[str] = []
    unassigned_options: list[str] = []

    # Join adjacent short color codes: D + BE → D/BE
    tokens = [_normalize_option_token(token) for token in option_tokens]
    tokens, _token_repair_reasons = repair_option_tokens(tokens)
    if len(tokens) >= 2:
        joined = "/".join(tokens)
        resolved_joined = resolve_color(joined)
        if resolved_joined and all(len(token) <= 3 for token in tokens):
            color_options.append(resolved_joined)
            tokens = []

    for token in tokens:
        if not token:
            continue
        if _SIZE_PATTERN.fullmatch(token.strip()):
            size_options.append(token.strip().upper())
            continue
        # FREE → R타E 등: 색상 uncertain으로 올리지 말고 사이즈로 흡수.
        if looks_like_mangled_free_size(token):
            size_options.append("FREE")
            continue
        resolved = resolve_color(token)
        if resolved:
            color_options.append(resolved)
            continue
        unassigned_options.append(token)

    evidence = _evidence(option_items)
    unique_colors = list(dict.fromkeys(color_options))
    if len(unique_colors) == 1 and not unassigned_options:
        color_field = _field(unique_colors[0], "extracted", evidence, [])
    elif unique_colors and not unassigned_options:
        color_field = _field(
            " / ".join(unique_colors),
            "uncertain",
            evidence,
            ["multiple_color_options"],
        )
    elif unique_colors or unassigned_options:
        color_value = " / ".join(
            token
            for token in option_tokens
            if token and not _SIZE_PATTERN.fullmatch(token.strip())
        ) or None
        color_field = _field(
            color_value,
            "uncertain",
            evidence,
            ["color_option_unrecognized_or_ambiguous"],
        )
    else:
        color_field = _field(None, "missing", [], ["not_found_in_ocr_text"])

    if len(size_options) == 1:
        size_field = _field(size_options[0], "extracted", evidence, [])
    elif len(size_options) > 1:
        size_field = _field(
            " / ".join(size_options),
            "uncertain",
            evidence,
            ["multiple_size_options"],
        )
    elif len(unassigned_options) > 1 or any(token.isdigit() for token in unassigned_options):
        size_field = _field(
            None,
            "uncertain",
            evidence,
            ["option_may_contain_unrecognized_size"],
        )
    else:
        size_field = _field(None, "missing", [], ["not_found_in_ocr_text"])

    return color_field, size_field, unassigned_options


_SLASH_QTY_CELL = re.compile(
    r"^[√✓✔☑☒×xX\s]*[/／]\s*(-?\d{1,3})\s*$"
)


def _extract_quantity_from_text(text: str) -> int | None:
    stripped = text.strip()
    if not stripped:
        return None
    # OCR often prints qty as "/2" between unit and total (아미 베이지 바지).
    slash_qty = _SLASH_QTY_CELL.fullmatch(stripped)
    if slash_qty:
        value = int(slash_qty.group(1))
        if 1900 <= abs(value) <= 2100 or abs(value) > 999:
            return None
        return value
    if "/" in stripped or "／" in stripped:
        # Product/option cells must never yield quantity (e.g. DK-2B2, 0PS).
        return None
    if _DATE_TAIL.fullmatch(stripped):
        return None
    if _is_money_text(stripped):
        return None
    if _INTEGER_PATTERN.fullmatch(stripped):
        value = int(stripped)
        # Reject years mistaken as qty.
        if 1900 <= abs(value) <= 2100:
            return None
        return value
    match = _QTY_CELL.fullmatch(stripped)
    if not match:
        return None
    value = int(match.group(1))
    if 1900 <= abs(value) <= 2100:
        return None
    if abs(value) > 999:
        return None
    return value


def _qty_from_glued_money_tail(text: str) -> int | None:
    _name, money_tail = _split_glued_name_money(text)
    if not money_tail:
        return None
    match = re.search(
        r"-?\d{1,3}(?:,\d{3})+\s+(-?\d{1,3})\s+-?\d{1,3}(?:,\d{3})+",
        money_tail,
    )
    if not match:
        return None
    value = int(match.group(1))
    if 1900 <= abs(value) <= 2100 or abs(value) > 999:
        return None
    return value


def _infer_qty_from_unit_total(amounts: list[int]) -> tuple[int, str] | None:
    """단가(가운데) × 수량 = 총액(오른쪽) → 수량 = 총액 ÷ 단가."""
    if len(amounts) < 2:
        return None
    unit, total = amounts[0], amounts[-1]
    if unit == 0:
        return None
    if unit == total:
        return (1 if unit > 0 else -1), "quantity_inferred_from_equal_unit_and_total"
    # Truncated unit OCR first: 15,00→1500 vs 15,000 must become 15,000→qty 1,
    # not 15000÷1500=10. Same for 22,00→22,000 and 24,0i→24,000.
    padded = _pad_truncated_unit_to_total(unit, total)
    if padded is not None and padded != 0 and padded != unit and total % padded == 0:
        inferred = total // padded
        if 1 <= abs(inferred) <= 99:
            return inferred, "quantity_inferred_from_padded_unit_and_total"
    if total % unit == 0:
        inferred = total // unit
        if 1 <= abs(inferred) <= 99:
            return inferred, "quantity_inferred_from_unit_and_total"
    return None


def _parse_quantity(
    items: list[dict[str, Any]],
    money_items: list[dict[str, Any]],
) -> dict[str, Any]:
    quantity_candidates: list[dict[str, Any]] = []
    for item in items:
        if _is_money_text(item["text"]):
            continue
        value = _extract_quantity_from_text(item["text"])
        if value is None:
            value = _qty_from_glued_money_tail(item["text"])
        if value is None:
            continue
        quantity_candidates.append({**item, "quantity_value": value})

    money_centers = [
        item["x_center"] for item in money_items if item["x_center"] is not None
    ]
    amounts = [
        amount
        for amount in (_money_amount(item["text"]) for item in money_items)
        if amount is not None
    ]
    inferred = _infer_qty_from_unit_total(amounts)

    positioned: list[dict[str, Any]] = []
    if len(money_centers) >= 2:
        left_center, right_center = sorted(money_centers)[0], sorted(money_centers)[-1]
        positioned = [
            item
            for item in quantity_candidates
            if item["x_center"] is not None
            and left_center < item["x_center"] < right_center
        ]
        if len(positioned) == 1:
            item = positioned[0]
            qty = item["quantity_value"]
            # Prefer math check: unit × qty == total when prices are clear.
            if inferred and inferred[0] != qty:
                return _field(
                    inferred[0],
                    "extracted",
                    _evidence([item, *money_items]),
                    [inferred[1], "quantity_corrected_by_unit_times_qty_equals_total"],
                )
            reasons = (
                ["quantity_verified_by_unit_times_qty_equals_total"] if inferred else []
            )
            return _field(
                qty,
                "extracted",
                _evidence([item, *(money_items if inferred else [])]),
                reasons,
            )
        if len(positioned) > 1:
            if inferred:
                matching = [
                    item for item in positioned if item["quantity_value"] == inferred[0]
                ]
                if len(matching) == 1:
                    return _field(
                        inferred[0],
                        "extracted",
                        _evidence([matching[0], *money_items]),
                        [inferred[1], "quantity_disambiguated_by_unit_total"],
                    )
                return _field(
                    inferred[0],
                    "extracted",
                    _evidence(money_items),
                    [inferred[1], "quantity_from_unit_total_over_ambiguous_tokens"],
                )
            return _field(
                None,
                "uncertain",
                _evidence(positioned),
                ["multiple_quantity_candidates_between_price_columns"],
            )

    # One clear small integer beside money columns (total OCR often garbled).
    if len(quantity_candidates) == 1 and money_items:
        item = quantity_candidates[0]
        qty = item["quantity_value"]
        if abs(qty) <= 99:
            if inferred and inferred[0] != qty:
                return _field(
                    inferred[0],
                    "extracted",
                    _evidence([item, *money_items]),
                    [inferred[1], "quantity_corrected_by_unit_times_qty_equals_total"],
                )
            reasons = (
                ["quantity_verified_by_unit_times_qty_equals_total"]
                if inferred
                else ["quantity_from_single_integer_near_price"]
            )
            return _field(
                qty,
                "extracted",
                _evidence([item, *(money_items if inferred else [])]),
                reasons,
            )

    if inferred and not quantity_candidates:
        return _field(
            inferred[0],
            "extracted",
            _evidence(money_items),
            [inferred[1]],
        )

    if inferred and quantity_candidates:
        # Math is stronger than a stray integer when prices check out.
        return _field(
            inferred[0],
            "extracted",
            _evidence(money_items),
            [inferred[1], "quantity_preferred_from_unit_total_over_tokens"],
        )

    if not quantity_candidates:
        return _field(None, "missing", [], ["quantity_not_detected_in_ocr_text"])

    if len(money_centers) != 2 or len(money_centers) != len(money_items):
        if len(quantity_candidates) == 1 and abs(quantity_candidates[0]["quantity_value"]) <= 99:
            item = quantity_candidates[0]
            return _field(
                item["quantity_value"],
                "extracted",
                _evidence([item]),
                ["quantity_from_single_integer_without_two_clear_prices"],
            )
        return _field(
            None,
            "uncertain",
            _evidence(quantity_candidates),
            ["quantity_not_positionally_distinguished_from_other_numbers"],
        )

    return _field(
        None,
        "uncertain",
        _evidence(quantity_candidates),
        ["quantity_not_between_two_price_candidates"],
    )


def _evidence(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "item_id": item["item_id"],
            "text": item["text"],
            "bbox": deepcopy(item["bbox"]),
            "polygon": deepcopy(item["polygon"]),
        }
        for item in items
    ]


def _field(
    value: str | int | None,
    status: FieldStatus,
    evidence: list[dict[str, Any]],
    reasons: list[str],
) -> dict[str, Any]:
    return {
        "value": value,
        "status": status,
        "evidence": deepcopy(evidence),
        "reasons": list(reasons),
    }
