"""OCR post-process: restore product_name / color / size boundaries.

Does not mutate OCR raw boxes. Operates on combined text / tokens only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from .color_aliases import COLOR_ALIASES, normalize_color_key, resolve_color


Confidence = Literal["high", "medium", "low"]

_SIZE_TOKEN = re.compile(
    r"^(?:FREE|ONE\s*SIZE|OS|F|XS|S|M|L|XL|[2-9]XL|(?:44|55|66|77|88))$",
    re.IGNORECASE,
)
_SIZE_TAIL = re.compile(
    r"(FREE|ONE\s*SIZE|OS|F|XS|S|M|L|XL|[2-9]XL|44|55|66|77|88)$",
    re.IGNORECASE,
)
_STYLE_HEAD = re.compile(r"^[A-Za-z]{0,6}-?\d{2,6}(?:-\d+)?X?$", re.IGNORECASE)
_COLOR_CODE_SUFFIXES = (
    "BK블랙",
    "BLACK",
    "BK",
    "WH",
    "WHT",
    "BE",
    "BL",
    "NV",
    "GR",
    "BR",
    "PK",
    "IV",
    "RD",
    "GN",
)


def normalize_option_separators(text: str) -> str:
    """Normalize fullwidth slash and odd whitespace; keep OCR meaning."""
    if not text:
        return ""
    cleaned = (
        str(text)
        .replace("／", "/")
        .replace("⁄", "/")
        .replace("∕", "/")
        .replace("＼", "/")
        .replace("∠", "/")  # 이레 등: L/BE → ∠L/B
        .replace("\u3000", " ")
        .replace("|", "/")
    )
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\s*/\s*", "/", cleaned)
    return cleaned.strip()


def _color_lexicon(*, for_glue: bool) -> list[tuple[str, str]]:
    """Return (surface, canonical) sorted longest-first.

    Short ambiguous OCR stubs (검/블/아/베/밤) are excluded from mid-string glue
    search so product names are not chopped arbitrarily. They still resolve as
    whole tokens via resolve_color().
    """
    short_ban = {"검", "블", "아", "베", "밤", "아이", "오트", "블ㄹ"}
    pairs: dict[str, str] = {}
    for alias, canonical in COLOR_ALIASES.items():
        surface = str(alias)
        if for_glue:
            if surface in short_ban or len(surface) < 2:
                continue
            # Never let "브라운" win over an explicit "다크브라운" span — longest first.
        pairs[surface] = canonical
        pairs[str(canonical)] = canonical
    # Prefer longer surfaces first (다크브라운 before 브라운).
    return sorted(pairs.items(), key=lambda item: len(item[0]), reverse=True)


# FREE OCR 오인식 (라원 등: FREE → R타E)
_MANGLED_FREE = frozenset(
    {
        "r타e",
        "rtae",
        "frfe",
        "flee",
        "fre",
        "ree",
        "frее",  # cyrillic e
        "ｆｒｅｅ",
    }
)


def looks_like_mangled_free_size(text: str) -> bool:
    """True when OCR junk is almost certainly FREE/OS, not a color word."""
    cleaned = re.sub(r"[\s_\-/]", "", str(text or "")).casefold()
    if not cleaned or len(cleaned) > 6:
        return False
    if _SIZE_TOKEN.fullmatch(str(text or "").strip()):
        return True
    if cleaned in _MANGLED_FREE:
        return True
    letters = re.sub(r"[^a-z]", "", cleaned)
    if 3 <= len(letters) <= 4 and set(letters) <= set("freeos"):
        from difflib import SequenceMatcher

        return SequenceMatcher(None, letters, "free").ratio() >= 0.5
    return False


def _match_size_token(text: str) -> str | None:
    cleaned = text.strip()
    if not cleaned:
        return None
    if _SIZE_TOKEN.fullmatch(cleaned):
        return cleaned.upper().replace("ONE SIZE", "FREE").replace("ONESIZE", "FREE")
    if looks_like_mangled_free_size(cleaned):
        return "FREE"
    return None


@dataclass
class OptionSplitResult:
    product_name: str | None
    color: str | None
    size: str | None
    confidence: Confidence
    method: str
    reasons: list[str] = field(default_factory=list)
    candidates: list[dict[str, Any]] = field(default_factory=list)
    ocr_raw: str = ""
    repaired: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "ocr_raw": self.ocr_raw,
            "product_name": self.product_name,
            "color": self.color,
            "size": self.size,
            "confidence": self.confidence,
            "method": self.method,
            "reasons": list(self.reasons),
            "candidates": list(self.candidates),
            "repaired": self.repaired,
        }


def _peel_trailing_size(text: str) -> tuple[str, str | None]:
    cleaned = text.strip()
    compact = cleaned.replace(" ", "")
    size_match = _SIZE_TAIL.search(compact)
    if not size_match:
        return cleaned, None
    size = size_match.group(1).upper()
    head = compact[: size_match.start()]
    return head, size


def _peel_size_from_color_token(token: str) -> tuple[str, str | None]:
    """Peel size only when the remainder is a known color — never split BL→B+L."""
    cleaned = token.strip()
    if not cleaned:
        return cleaned, None
    # Whole token is already a color code (BL=블루, BK=블랙, …).
    if resolve_color(cleaned):
        return cleaned, None
    head, size = _peel_trailing_size(cleaned)
    if not size or not head:
        return cleaned, None
    if resolve_color(head):
        return head, size
    return cleaned, None


def _peel_style_color_code(text: str) -> tuple[str, str | None] | None:
    compact = text.replace(" ", "")
    upper = compact.upper()
    for code in _COLOR_CODE_SUFFIXES:
        if not upper.endswith(code.upper()):
            continue
        head = compact[: -len(code)]
        if not head or not _STYLE_HEAD.fullmatch(head):
            continue
        resolved = resolve_color(code) or resolve_color(code.replace("BLACK", "BK"))
        return head, resolved or code.upper()
    return None


def _find_color_spans(compact: str) -> list[tuple[int, int, str, str]]:
    """Find non-overlapping longest color spans in compact text."""
    lexicon = _color_lexicon(for_glue=True)
    spans: list[tuple[int, int, str, str]] = []
    occupied = [False] * len(compact)
    lower = compact.casefold()
    for surface, canonical in lexicon:
        needle = surface.casefold()
        if not needle:
            continue
        start = 0
        while True:
            idx = lower.find(needle, start)
            if idx < 0:
                break
            end = idx + len(needle)
            if any(occupied[idx:end]):
                start = idx + 1
                continue
            # Require a boundary-ish start: beginning, or alphanumeric/hangul glued.
            spans.append((idx, end, compact[idx:end], canonical))
            for pos in range(idx, end):
                occupied[pos] = True
            start = end
    spans.sort(key=lambda item: item[0])
    return spans


def repair_glued_option_text(
    text: str,
    *,
    order_option_rows: list[dict[str, Any]] | None = None,
    remembered_color: str | None = None,
) -> OptionSplitResult:
    """Split glued name/color/size using separators, color lexicon, then order options."""
    ocr_raw = str(text or "")
    normalized = normalize_option_separators(ocr_raw)
    if not normalized:
        return OptionSplitResult(
            product_name=None,
            color=None,
            size=None,
            confidence="low",
            method="empty",
            reasons=["empty_text"],
            ocr_raw=ocr_raw,
        )

    # Remembered user color rule wins when the glued token matches the janggi side.
    if remembered_color:
        remembered_key = normalize_color_key(remembered_color)
        if remembered_key and remembered_key in normalize_color_key(normalized):
            # Still need structural split; remembered value applied after.
            pass

    slash_result = _split_with_slashes(normalized, ocr_raw=ocr_raw)
    if slash_result and slash_result.confidence == "high" and not slash_result.repaired:
        # Short OCR tokens (아/회) may alias to a color absent from this order
        # (아→아이보리 while 루리 options are 백메란지). Prefer order-aware split
        # or keep the raw slash token so supplier option rules (아→백메란지) apply.
        if order_option_rows and slash_result.color:
            order_colors = {
                normalize_color_key(resolve_color(row.get("option")) or row.get("option"))
                for row in order_option_rows
                if row.get("option")
            }
            slash_key = normalize_color_key(
                resolve_color(slash_result.color) or slash_result.color
            )
            if slash_key and slash_key not in order_colors:
                order_result = _split_with_order_options(
                    normalized,
                    order_option_rows,
                    ocr_raw=ocr_raw,
                )
                if order_result and order_result.color and order_result.confidence != "low":
                    return _apply_remembered_color(order_result, remembered_color)
                parts = [part.strip() for part in normalized.split("/") if part.strip()]
                if len(parts) >= 2:
                    raw_token = parts[1]
                    head, _tail = _peel_size_from_color_token(raw_token)
                    raw_color = head or raw_token
                    if raw_color and normalize_color_key(raw_color) != slash_key:
                        # Keep confidence high so product_name stays auto-confirmable;
                        # color stays the raw OCR token for supplier option rules.
                        slash_result = OptionSplitResult(
                            product_name=slash_result.product_name,
                            color=raw_color,
                            size=slash_result.size,
                            confidence="high",
                            method="slash_raw_token_for_order",
                            reasons=list(slash_result.reasons)
                            + ["kept_raw_slash_color_absent_from_order_options"],
                            ocr_raw=ocr_raw,
                            repaired=False,
                        )
        return _apply_remembered_color(slash_result, remembered_color)

    glue_result = _split_with_color_lexicon(normalized, ocr_raw=ocr_raw)
    order_result = None
    if order_option_rows:
        order_result = _split_with_order_options(
            normalized,
            order_option_rows,
            ocr_raw=ocr_raw,
        )

    chosen = _pick_best(slash_result, glue_result, order_result)
    return _apply_remembered_color(chosen, remembered_color)


def _apply_remembered_color(
    result: OptionSplitResult,
    remembered_color: str | None,
) -> OptionSplitResult:
    if not remembered_color or not result.color:
        return result
    # Only replace when OCR color token is the remembered janggi side / alias of it.
    if normalize_color_key(result.color) == normalize_color_key(remembered_color):
        return result
    if resolve_color(result.color) and resolve_color(remembered_color):
        if normalize_color_key(resolve_color(result.color)) == normalize_color_key(
            resolve_color(remembered_color)
        ):
            return result
    # Do not overwrite a distinct extracted color with a different remembered value.
    return result


def _split_with_slashes(text: str, *, ocr_raw: str) -> OptionSplitResult | None:
    if "/" not in text:
        return None
    parts = [part.strip() for part in text.split("/") if part.strip()]
    if not parts:
        return None
    product_name = parts[0]
    color = None
    size = None
    reasons: list[str] = []
    repaired = False

    # Fix glued name+color before first slash residue already in part0: 상품명블랙
    name_fix = _split_name_embedded_color(product_name)
    if name_fix:
        product_name, color = name_fix
        repaired = True
        reasons.append("split_glued_color_from_product_name")

    # Style code + BK before slash: BS-2368XBK
    style = _peel_style_color_code(product_name)
    if style and color is None:
        product_name, color = style
        repaired = True
        reasons.append("split_style_color_code_suffix")

    option_parts = parts[1:]
    for part in option_parts:
        size_token = _match_size_token(part)
        if size_token and size is None:
            size = size_token
            continue
        # 블랙F glued in one slash segment (never BL→B+L)
        head, tail_size = _peel_size_from_color_token(part)
        if tail_size and size is None:
            size = tail_size
            repaired = True
            reasons.append("split_glued_size_from_color_token")
            part = head
        resolved = resolve_color(part)
        if resolved and color is None:
            color = resolved
            continue
        if color is None and part:
            # Unrecognized color token — keep raw, mark medium
            color = part
            reasons.append("color_token_unresolved")

    # 이레 등: L/BE → ∠L/B 로 E가 잘리면 size 뒤 단독 B 는 BE(베이지).
    if (
        color
        and size
        and re.fullmatch(r"B", str(color), flags=re.IGNORECASE)
        and not re.fullmatch(r"BK|BLACK", str(color), flags=re.IGNORECASE)
    ):
        color = resolve_color("BE") or "베이지"
        repaired = True
        reasons.append("expanded_truncated_be_after_size")
        reasons = [r for r in reasons if r != "color_token_unresolved"]

    confidence: Confidence = "high"
    if "color_token_unresolved" in reasons:
        confidence = "medium"
    if color is None and size is None and len(parts) == 1:
        return None
    method = "slash_repaired" if repaired else "slash"
    return OptionSplitResult(
        product_name=product_name or None,
        color=color,
        size=size,
        confidence=confidence,
        method=method,
        reasons=reasons,
        ocr_raw=ocr_raw,
        repaired=repaired,
    )


def _split_name_embedded_color(name: str) -> tuple[str, str] | None:
    compact = name.replace(" ", "")
    if not compact:
        return None
    spans = _find_color_spans(compact)
    # Prefer a color that ends the product-name token (glued at end).
    end_spans = [span for span in spans if span[1] == len(compact)]
    if len(end_spans) == 1:
        start, _end, _surface, canonical = end_spans[0]
        if start >= 2:
            return compact[:start], canonical
    # Short stubs are banned mid-name, but trailing 회/검 on OCR like
    # 원패스회/검베아회 is the real color when the slash tail is garbage.
    if not end_spans:
        for short in ("회", "검", "베", "아"):
            if not compact.endswith(short) or len(compact) <= len(short) + 2:
                continue
            resolved = resolve_color(short)
            if not resolved:
                continue
            return compact[: -len(short)], resolved
    # Color in the middle is ambiguous (color word inside product name).
    return None


def _split_with_color_lexicon(text: str, *, ocr_raw: str) -> OptionSplitResult | None:
    compact = text.replace(" ", "").replace("/", "")
    # Keep slash-aware path separate; here handle slash-less or residual glue.
    working = text.replace(" ", "")
    has_slash = "/" in working
    if has_slash:
        # Already handled primarily by slash splitter; lexicon only for leftovers.
        return None

    candidates: list[OptionSplitResult] = []

    style = _peel_style_color_code(working)
    if style:
        name, color = style
        candidates.append(
            OptionSplitResult(
                product_name=name,
                color=color,
                size=None,
                confidence="high",
                method="style_color_code",
                reasons=["split_style_color_code_suffix"],
                ocr_raw=ocr_raw,
                repaired=True,
            )
        )

    head, size = _peel_trailing_size(working)
    # Pure color[+size] token with no product name: 블랙F
    whole_color = resolve_color(head)
    if whole_color and size and head == working.replace(" ", "")[: len(head)]:
        candidates.append(
            OptionSplitResult(
                product_name=None,
                color=whole_color,
                size=size,
                confidence="high",
                method="color_size_token",
                reasons=["split_glued_color_size_token"],
                ocr_raw=ocr_raw,
                repaired=True,
            )
        )
    spans = _find_color_spans(head)
    end_spans = [span for span in spans if span[1] == len(head)]
    if len(end_spans) == 1:
        start, _end, _surface, canonical = end_spans[0]
        if start >= 2:
            conf: Confidence = "high" if size else "medium"
            candidates.append(
                OptionSplitResult(
                    product_name=head[:start],
                    color=canonical,
                    size=size,
                    confidence=conf,
                    method="color_lexicon",
                    reasons=["split_glued_color_lexicon"]
                    + (["split_glued_trailing_size"] if size else []),
                    ocr_raw=ocr_raw,
                    repaired=True,
                )
            )
        elif start == 0 and size and canonical:
            candidates.append(
                OptionSplitResult(
                    product_name=None,
                    color=canonical,
                    size=size,
                    confidence="high",
                    method="color_size_token",
                    reasons=["split_glued_color_size_token"],
                    ocr_raw=ocr_raw,
                    repaired=True,
                )
            )
    elif len(end_spans) > 1:
        cand_payload = [
            {
                "product_name": head[:span[0]],
                "color": span[3],
                "size": size,
            }
            for span in end_spans
            if span[0] >= 2
        ]
        candidates.append(
            OptionSplitResult(
                product_name=None,
                color=None,
                size=size,
                confidence="low",
                method="color_lexicon_ambiguous",
                reasons=["multiple_color_boundaries"],
                candidates=cand_payload,
                ocr_raw=ocr_raw,
                repaired=False,
            )
        )
    elif size and not end_spans:
        # Size peeled but no color — maybe "상품명 F" only.
        pass

    # Space-separated name + color(+size): "상품명 블랙F"
    if " " in text:
        left, right = text.rsplit(" ", 1)
        right_compact = right.replace(" ", "")
        right_head, right_size = _peel_trailing_size(right_compact)
        resolved = resolve_color(right_head)
        if resolved and left.strip():
            candidates.append(
                OptionSplitResult(
                    product_name=left.strip(),
                    color=resolved,
                    size=right_size or size,
                    confidence="high",
                    method="space_color_token",
                    reasons=["split_space_separated_color"],
                    ocr_raw=ocr_raw,
                    repaired=True,
                )
            )

    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    # Multiple methods — if they agree, keep; else ambiguous review.
    names = {(c.product_name, c.color, c.size) for c in candidates if c.product_name}
    if len(names) == 1:
        best = max(candidates, key=lambda item: {"high": 3, "medium": 2, "low": 1}[item.confidence])
        return best
    return OptionSplitResult(
        product_name=candidates[0].product_name,
        color=candidates[0].color,
        size=candidates[0].size,
        confidence="low",
        method="color_lexicon_ambiguous",
        reasons=["multiple_split_candidates"],
        candidates=[c.as_dict() for c in candidates],
        ocr_raw=ocr_raw,
        repaired=False,
    )


def _split_with_order_options(
    text: str,
    order_rows: list[dict[str, Any]],
    *,
    ocr_raw: str,
) -> OptionSplitResult | None:
    """Use supplier order catalog to find a unique name|option boundary."""
    compact = normalize_option_separators(text).replace(" ", "")
    compact_cf = compact.casefold()
    hits: list[OptionSplitResult] = []

    # Unique product-name prefixes present in order rows.
    names = sorted(
        {
            str(row.get("product_name") or "").strip()
            for row in order_rows
            if str(row.get("product_name") or "").strip()
        },
        key=len,
        reverse=True,
    )
    for product_name in names:
        name_key = product_name.replace(" ", "")
        if len(name_key) < 2:
            continue
        if not compact_cf.startswith(name_key.casefold()):
            continue
        remainder = compact[len(name_key) :]
        remainder = remainder.lstrip("/")
        if not remainder:
            # Name-only match — weak without option.
            continue
        # Remainder should be color[/]size matching an order option for this product.
        matching_rows = [
            row
            for row in order_rows
            if str(row.get("product_name") or "").replace(" ", "").casefold()
            == name_key.casefold()
        ]
        option_hits: list[tuple[str | None, str | None, dict[str, Any]]] = []
        for row in matching_rows:
            option = str(row.get("option") or "").strip()
            opt_compact = option.replace(" ", "").replace("／", "/")
            if not opt_compact:
                continue
            if remainder.casefold() == opt_compact.casefold() or remainder.casefold() == opt_compact.replace("/", "").casefold():
                color_part, size_part = _option_parts(option)
                option_hits.append((color_part, size_part, row))
                continue
            # remainder like 블랙F vs option 블랙/F
            color_part, size_part = _option_parts(option)
            rebuilt = f"{color_part or ''}{size_part or ''}"
            rebuilt_slash = "/".join(part for part in (color_part, size_part) if part)
            if remainder.casefold() in {
                rebuilt.casefold(),
                rebuilt_slash.replace("/", "").casefold(),
                (color_part or "").casefold(),
            }:
                option_hits.append((color_part, size_part, row))

        unique = {(c, s) for c, s, _row in option_hits}
        if len(unique) == 1:
            color, size = next(iter(unique))
            hits.append(
                OptionSplitResult(
                    product_name=product_name,
                    color=resolve_color(color) or color,
                    size=(size.upper() if size else None),
                    confidence="high",
                    method="order_option_unique",
                    reasons=["split_by_unique_order_option"],
                    candidates=[
                        {
                            "excel_row": row.get("excel_row"),
                            "product_name": row.get("product_name"),
                            "option": row.get("option"),
                        }
                        for _c, _s, row in option_hits[:5]
                    ],
                    ocr_raw=ocr_raw,
                    repaired=True,
                )
            )
        elif len(unique) > 1:
            hits.append(
                OptionSplitResult(
                    product_name=product_name,
                    color=None,
                    size=None,
                    confidence="low",
                    method="order_option_ambiguous",
                    reasons=["multiple_order_option_matches"],
                    candidates=[
                        {
                            "excel_row": row.get("excel_row"),
                            "product_name": row.get("product_name"),
                            "option": row.get("option"),
                        }
                        for _c, _s, row in option_hits[:8]
                    ],
                    ocr_raw=ocr_raw,
                    repaired=False,
                )
            )

    if not hits:
        return None
    unique_high = [hit for hit in hits if hit.confidence == "high"]
    if len(unique_high) == 1:
        return unique_high[0]
    if len(unique_high) > 1:
        # Multiple product prefixes matched — prefer longest name, but only if alone at that length.
        longest = max(len(hit.product_name or "") for hit in unique_high)
        top = [hit for hit in unique_high if len(hit.product_name or "") == longest]
        if len(top) == 1:
            return top[0]
        return OptionSplitResult(
            product_name=None,
            color=None,
            size=None,
            confidence="low",
            method="order_option_ambiguous",
            reasons=["multiple_order_product_prefixes"],
            candidates=[hit.as_dict() for hit in top[:8]],
            ocr_raw=ocr_raw,
            repaired=False,
        )
    # Only ambiguous hits
    return hits[0]


def _option_parts(option: str) -> tuple[str | None, str | None]:
    parts = [part.strip() for part in normalize_option_separators(option).split("/") if part.strip()]
    if not parts:
        return None, None
    if len(parts) == 1:
        size = _match_size_token(parts[0])
        if size:
            return None, size
        return parts[0], None
    size = _match_size_token(parts[-1])
    if size:
        color = "/".join(parts[:-1]) if len(parts) > 2 else parts[0]
        return color, size
    return parts[0], parts[-1]


def _pick_best(
    *results: OptionSplitResult | None,
) -> OptionSplitResult:
    present = [item for item in results if item is not None]
    if not present:
        return OptionSplitResult(
            product_name=None,
            color=None,
            size=None,
            confidence="low",
            method="none",
            reasons=["no_split_applied"],
            ocr_raw="",
        )
    # Prefer unique order high, then lexicon/slash high repaired, then others.
    rank = {
        ("order_option_unique", "high"): 100,
        ("slash_repaired", "high"): 90,
        ("color_lexicon", "high"): 85,
        ("style_color_code", "high"): 85,
        ("space_color_token", "high"): 80,
        ("slash", "high"): 70,
        ("slash_repaired", "medium"): 60,
        ("color_lexicon", "medium"): 55,
    }
    def score(item: OptionSplitResult) -> int:
        return rank.get((item.method, item.confidence), 10 if item.confidence == "high" else 0)

    present.sort(key=score, reverse=True)
    best = present[0]
    # If best is ambiguous low, keep it for review UI.
    return best


def repair_option_tokens(tokens: list[str]) -> tuple[list[str], list[str]]:
    """Repair individual option tokens like '블랙F' → ['블랙','F']."""
    repaired: list[str] = []
    reasons: list[str] = []
    for token in tokens:
        normalized = normalize_option_separators(token)
        if not normalized:
            continue
        if "/" in normalized:
            repaired.extend(part for part in normalized.split("/") if part)
            if "／" in token or normalized != token.strip():
                reasons.append("normalized_option_separator")
            continue
        head, size = _peel_size_from_color_token(normalized)
        if size and head and resolve_color(head):
            repaired.append(resolve_color(head) or head)
            repaired.append(size)
            reasons.append("split_glued_color_size_token")
            continue
        repaired.append(normalized)
    return repaired, list(dict.fromkeys(reasons))
