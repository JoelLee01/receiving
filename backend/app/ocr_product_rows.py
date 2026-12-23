from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any, Literal

from .ocr_rows import structure_ocr_rows


_SUMMARY_TERMS = ("소계", "합계", "총계", "total")
_AMOUNT_PATTERN = re.compile(r"(?<!\d)-?\d{1,3}(?:,\d{3})+(?!\d)")
_LOOSE_AMOUNT_PATTERN = re.compile(r"(?<!\d)-?\d{4,7}(?!\d)")
_PRODUCT_TEXT_PATTERN = re.compile(r"[A-Za-z가-힣]")
_QTY_HINT = re.compile(r"(?<!\d)(-?\d{1,3})(?!\d)")
_HEADER_NOISE = (
    "notice",
    "영수증",
    "영수",
    "발송전표",
    "공급받는",
    "청평화",
    "카카오",
    "신상마켓",
    "세금계산서",
    "예금주",
    "입금",
    "입급",
    "전화",
    "tel",
    "mobile",
    "hp:",
    "핸드폰",
    "부가세",
    "전잔",
    "당잔",
    "매입",
    "청구",
    "online",
    "vat",
    "귀하",
    "은행",
    "온행",
    "계좌",
    "결제",
    "접수일시",
    "접수입시",
    "거래처명",
    "공급처",
    "출고",
    "판매 1품",
    "판매1품",
    "미송출고",
    "화물",
    "택배",
    "컬러교환",
    "반품불가",
    "사업자",
)
_HANGUL = re.compile(r"[가-힣]")
_LATIN_TOKEN = re.compile(r"[A-Za-z]{2,}")
_FREE_SIZE = frozenset({"f", "free", "onesize", "os", "원사이즈"})
# Product-name cues — must not be treated as color/size-only option fragments.
_PRODUCT_NAME_HINT = re.compile(
    r"(원피스|ops|세트|팬츠|자켓|블라우스|스커트|티셔츠|니트|가디건|코트|점퍼|"
    r"슬랙스|데님|청바지|원핏|투피스|쓰리피스|맨투맨|후드|셔츠|트레이닝)",
    re.IGNORECASE,
)
_PHONE = re.compile(
    r"(?:010|011|016|017|018|019)[-).]?\d{3,4}[-.]?\d{4}"
    r"|(?<!\d)02[-).]\d{3,4}[-.]?\d{4}",
    re.IGNORECASE,
)
_ACCOUNT_HINT = re.compile(
    r"(?:신한|국민|우리|하나|기업|농협)\s*[:：]?\s*\d"
    r"|계좌\s*[:：]"
    r"|입급처"
    r"|사업자계좌"
    r"|\d{3}-\d{2,6}-\d{2,6}-\d{2,6}",  # 3+ hyphen bank forms
    re.IGNORECASE,
)
_DATE_TOKEN = re.compile(r"\d{2,4}[-./]\d{1,2}[-./]\d{1,2}")
_SALE_SUMMARY = re.compile(
    r"^\*?[*※]?\s*판매(?:\s*[-·.]?\s*\d*\s*품?)?\s*$"
    r"|^\*?[*※]?\s*판매\s*[-·.]"
    r"|^[-–—\s]*판매[-–—\s]*\d*\s*품",
    re.IGNORECASE,
)
_NON_PRODUCT_SUMMARY = re.compile(
    r"미송\s*접수"
    r"|온라인\s*[결겹]\s*제"
    r"|발송\s*소계"
    r"|미발송\s*소계",
    re.IGNORECASE,
)

CandidateStatus = Literal["candidate", "non_product", "uncertain"]
BandRole = Literal[
    "summary",
    "header",
    "name_price",
    "name_option",
    "name_like",
    "price_like",
    "option_like",
    "noise",
]


def generate_product_row_candidates(
    page_data: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Create review-only row candidates from an OCR page without changing it.

    Visual bands stay one-per-print-line. Adjacent complementary bands (name /
    option / price) may be linked into one product-row candidate so field
    parsing sees the full line, while absorbed bands keep a non-product shell
    and original ``band_grouping``.
    """
    bands = structure_ocr_rows(page_data)
    candidates = [_build_candidate(band) for band in bands]
    _link_adjacent_product_parts(candidates)
    _mark_overlapping_bands(candidates)
    return candidates


def _build_candidate(band: dict[str, Any]) -> dict[str, Any]:
    status = _classify_band(band["combined_text"])
    reasons = list(band["review_reasons"])
    if status == "candidate":
        reasons.extend(
            [
                "candidate_not_confirmed_as_product_row",
                "quantity_price_roles_unconfirmed",
                "sale_return_context_unconfirmed",
            ]
        )
        if sum(bool(text.strip()) for text in band["raw_texts"]) > 1:
            reasons.append("multiple_text_regions_may_include_fragments")
    elif status == "non_product":
        reasons.extend(
            [
                "subtotal_or_total_text",
                "non_product_classification_requires_review",
            ]
        )
    else:
        reasons.append("row_type_unclassified")

    return {
        "row_id": band["row_id"],
        "source_page": deepcopy(band["source_page"]),
        "source_item_ids": deepcopy(band["source_item_ids"]),
        "raw_texts": deepcopy(band["raw_texts"]),
        "combined_text": band["combined_text"],
        "bbox": deepcopy(band["bbox"]),
        "source_coordinates": deepcopy(band["source_coordinates"]),
        "is_product_row_candidate": (
            True if status == "candidate" else False if status == "non_product" else None
        ),
        "row_candidate_status": status,
        "review_required": True,
        "review_reasons": list(dict.fromkeys(reasons)),
        "band_grouping": deepcopy(band),
        "linked_band_row_ids": [],
        "band_link_evidence": [],
        "extraction_confidence": "high" if status == "candidate" else "low",
    }


def _classify_band(text: str) -> CandidateStatus:
    role = _text_role(text)
    if role == "summary":
        return "non_product"
    if role in {"name_price", "name_option"}:
        return "candidate"
    if role == "name_like" and _has_amount(text):
        return "candidate"
    return "uncertain"


def _normalize_moneyish_text(text: str) -> str:
    """Repair common money OCR litter so band roles see real amounts.

    Examples: ``24,OU0`` → ``24,000``, ``336, 000`` → ``336,000``,
    ``157010`` → ``15,000`` (thousands OCR with inserted noise digit).
    """
    from .ocr_product_parser import _repair_money_text

    parts: list[str] = []
    for raw in re.split(r"(\s+)", str(text or "")):
        if not raw or raw.isspace():
            parts.append(raw)
            continue
        collapsed = re.sub(r",\s+", ",", raw.strip())
        collapsed = re.sub(r"\s+,", ",", collapsed)
        repaired = _repair_money_text(collapsed)
        if repaired:
            parts.append(repaired)
            continue
        digits = re.sub(r"[^\d]", "", collapsed)
        # 15xxxx / 24xxxx wholesale unit often OCR of NN,000 with junk mid-digits.
        m = re.fullmatch(r"(\d{2})(\d{4})", digits)
        if m and 10 <= int(m.group(1)) <= 99:
            tail = m.group(2)
            if tail == "0000" or re.fullmatch(r"[07]\d{3}", tail):
                parts.append(f"{m.group(1)},000")
                continue
        parts.append(raw)
    return "".join(parts)


def _has_substantial_product_text(text: str) -> bool:
    """Require Hangul or a 2+ letter Latin/code token — not a lone 'p'/'M'."""
    # Strip money (incl. OCR litter) so 24,OU0 / 22,000 are not style codes.
    normalized = _normalize_moneyish_text(text)
    without_money = _AMOUNT_PATTERN.sub(" ", normalized)
    without_money = _LOOSE_AMOUNT_PATTERN.sub(" ", without_money)
    # Qty crumbs left after money strip are not product titles.
    without_money = re.sub(r"(?<!\d)\d{1,3}(?!\d)", " ", without_money)
    if _HANGUL.search(without_money):
        # Pure date/time hangul crumbs like '(월)' alone are not products.
        stripped = re.sub(r"[\d\s\-./:()월화수목금토일]", "", without_money)
        if len(stripped) >= 2:
            return True
        if _LATIN_TOKEN.search(without_money) or re.search(r"[A-Za-z]+\-\d", without_money):
            return True
        return False
    if _LATIN_TOKEN.search(without_money) or re.search(r"[A-Za-z]+\-\d{2,}", without_money):
        return True
    # Bare style codes like 1547/BE or BS-2325 — not OCR crumbs such as 202b.(/5.
    stripped = without_money.strip()
    if re.match(r"^(?:\d{3,6}|[A-Za-z]{1,4}-?\d{2,6})\s*/", stripped):
        return True
    return False


def _text_role(text: str) -> BandRole:
    normalized = re.sub(r"\s+", "", text).casefold()
    if any(term in normalized for term in _SUMMARY_TERMS):
        return "summary"
    if _looks_like_header(normalized, text):
        return "header"

    money_normalized = _normalize_moneyish_text(text)
    has_product = _has_substantial_product_text(text)
    has_slash = "/" in text
    has_amount = _has_amount(money_normalized) or _has_amount(text)
    digit_onlyish = bool(
        re.fullmatch(r"[\d,\.\s\-√✓✔pP]+", money_normalized.strip() or "x")
        or re.fullmatch(r"[\d,\.\s\-√✓✔pPOUouIiLl]+", text.strip() or "x")
    )

    if has_slash and _looks_like_option_fragment(text):
        return "option_like"
    # Price/qty-only bands must not look like a second product name
    # (이레: "24,OU0 14 336, 000" was name_like → refused absorb into LE-2201).
    if has_amount and not has_product:
        return "price_like"
    if has_product and has_amount:
        return "name_price"
    if has_product and has_slash:
        return "name_option"
    if has_product and not has_amount and not digit_onlyish:
        if len(re.sub(r"\s+", "", text)) >= 2:
            return "name_like"
    if has_amount or (digit_onlyish and _QTY_HINT.search(text)):
        return "price_like"
    if has_slash and not has_product:
        return "option_like"
    return "noise"


def _looks_like_option_fragment(text: str) -> bool:
    """Color/size-only bands such as '다크브라문/F(1)' or '블랙/F'.

    Must not classify real product titles like '캐시원피스/파스템퍼플/F' or
    '8184 보카시ops/붙랙/F' as option fragments.
    """
    cleaned = text.strip()
    if not cleaned or len(cleaned) > 28:
        return False
    head = cleaned.split("/", 1)[0].strip()
    if not head:
        return True
    # Style-code + name (1547/BE, BS-2325/BK/F) is a product line, not an option.
    if re.match(r"^(?:\d{3,6}|[A-Za-z]{1,4}-?\d{2,6})\b", head):
        return False
    if _PRODUCT_NAME_HINT.search(head):
        return False
    # Real product titles are longer Hangul compounds; option heads are short.
    hangul_len = len(_HANGUL.findall(head))
    if hangul_len >= 6 and not re.search(
        r"(블랙|화이트|베이지|그레이|브라운|핑크|네이비|아이보리|크림|레드|블루|카키|차콜|오트)",
        head,
    ):
        return False
    if re.fullmatch(
        r"(?:FREE|ONE\s*SIZE|OS|F|XS|S|M|L|XL|[2-9]XL|44|55|66|77|88)",
        head,
        flags=re.IGNORECASE,
    ):
        return True
    from .color_aliases import resolve_color

    if resolve_color(head):
        return True
    # Short OCR color-ish tokens with trailing size — require color evidence.
    # Do not treat arbitrary Hangul≤5 + /F as options (that killed 캐시원피스/…/F).
    if (
        hangul_len <= 5
        and re.search(r"/[A-Za-z0-9]{1,4}(?:\(\d+\))?$", cleaned)
        and (
            resolve_color(head)
            or re.search(
                r"(블랙|화이트|베이지|그레이|브라운|핑크|네이비|아이보리|크림|레드|블루|카키|차콜|오트|보라|퍼플)",
                head,
            )
        )
    ):
        return True
    return False


def _looks_like_header(normalized: str, text: str) -> bool:
    if any(token in normalized for token in _HEADER_NOISE):
        return True
    if "품명" in text and "단가" in text:
        return True
    if re.search(r"잔\s*:", text) or normalized.endswith("잔:") or "당잔" in normalized:
        return True
    if "기존잔" in normalized or normalized.startswith("기존잔"):
        return True
    # Strip dates before phone/account checks so sale-date tails are not accounts.
    without_dates = _DATE_TOKEN.sub(" ", text)
    if _PHONE.search(without_dates) or _ACCOUNT_HINT.search(without_dates):
        return True
    if _SALE_SUMMARY.match(text.strip()) or _SALE_SUMMARY.search(text.strip()):
        return True
    if _NON_PRODUCT_SUMMARY.search(text):
        return True
    # Bare "판매 … amount" without a real product title.
    if re.match(r"^\*?[*※]?\s*판매\b", text.strip()) and not re.search(
        r"[가-힣]{2,}", re.sub(r"판매|품", "", text)
    ):
        return True
    # Claim / balance / timestamp header lines (not product rows that append a date).
    if _DATE_TOKEN.search(text) and (
        "청구" in text or "발송" in text or re.search(r"\d{1,2}:\d{2}", text)
    ):
        return True
    if re.search(r"(?:전|당|기존)\s*잔", text) or "당잔" in normalized or "전잔" in normalized:
        return True
    if _DATE_TOKEN.search(text) and not _AMOUNT_PATTERN.search(text):
        remainder = re.sub(r"[\d\-./:\s()월화수목금토일]", "", text)
        if len(remainder) < 3:
            return True
    # OCR garbage crumbs (모아모아-style).
    if len(re.sub(r"[\s./]", "", text)) <= 6 and not _has_substantial_product_text(text):
        if not _AMOUNT_PATTERN.search(text):
            return True
    return False


def _has_amount(text: str) -> bool:
    normalized = _normalize_moneyish_text(text)
    if _AMOUNT_PATTERN.search(normalized) or _AMOUNT_PATTERN.search(text):
        return True
    # OCR sometimes drops commas: 22000 next to qty. Ignore years / clock nums.
    for match in _LOOSE_AMOUNT_PATTERN.finditer(normalized):
        value = abs(int(match.group(0)))
        if 1900 <= value <= 2100:
            continue
        if value >= 3000 and value % 100 == 0:
            return True
        if value >= 10000:
            return True
    return False


def _incomplete_option_tail(text: str) -> str | None:
    """Last slash segment when it looks truncated (e.g. '세' from '세미롱')."""
    cleaned = str(text or "").strip()
    if "/" not in cleaned:
        return None
    last = cleaned.rsplit("/", 1)[-1].strip()
    if not last:
        return None
    match = re.match(r"^([A-Za-z가-힣]{1,3})", last)
    if not match:
        return None
    token = match.group(1)
    if token.casefold() in _FREE_SIZE:
        return None
    if re.fullmatch(r"(?:XS|S|M|L|XL|[2-9]XL|44|55|66|77|88)", token, flags=re.IGNORECASE):
        return None
    from .color_aliases import resolve_color

    # Full known colors are complete; tiny aliases (검/아/베) may still be wraps.
    resolved = resolve_color(token)
    tiny_aliases = {"검", "블", "아", "베", "밤", "오트", "아이"}
    if resolved and token not in tiny_aliases and len(_HANGUL.findall(token)) >= 2:
        return None
    if len(token) <= 2 and _HANGUL.search(token):
        return token
    if len(token) == 3 and not resolved and _HANGUL.search(token):
        return token
    return None


def _wrap_continuation_head(text: str) -> str | None:
    """Leading short Hangul on a wrap line (e.g. '미롱' from '미롱 17,000 1')."""
    cleaned = str(text or "").strip()
    if not cleaned or "/" in cleaned:
        return None
    match = re.match(r"^([가-힣]{1,6})", cleaned)
    if not match:
        return None
    head = match.group(1)
    if _PRODUCT_NAME_HINT.search(head):
        return None
    rest = cleaned[len(head) :].strip()
    if rest:
        rest_compact = re.sub(r"[\d,.\s\-√✓✔pP]+", "", rest)
        if rest_compact and _PRODUCT_NAME_HINT.search(rest_compact):
            return None
        if len(_HANGUL.findall(rest_compact)) > 2:
            return None
    if _looks_like_header(head.casefold(), head):
        return None
    return head


def _looks_like_wrap_continuation(text: str) -> bool:
    return _wrap_continuation_head(text) is not None


def _merge_incomplete_option_text(primary_text: str, continuation_head: str) -> str:
    """Glue wrap head onto the truncated last slash token: 세 + 미롱 → 세미롱."""
    text = str(primary_text or "")
    head = str(continuation_head or "").strip()
    if not text or not head or "/" not in text:
        return f"{text} {head}".strip()
    prefix, last = text.rsplit("/", 1)
    match = re.match(r"^(\s*)([A-Za-z가-힣]{1,3})(.*)$", last)
    if not match:
        return f"{text}{head}"
    return f"{prefix}/{match.group(1)}{match.group(2)}{head}{match.group(3)}"


def _absorb_wrap_continuation(primary: dict[str, Any], neighbor: dict[str, Any]) -> None:
    """Merge a truncated option wrap line into the product row above it."""
    if not neighbor.get("source_item_ids"):
        return
    cont_head = _wrap_continuation_head(neighbor.get("combined_text") or "")
    if not cont_head:
        return

    raw_texts = list(primary.get("raw_texts") or [])
    merged = False
    for idx in range(len(raw_texts) - 1, -1, -1):
        piece = str(raw_texts[idx] or "")
        if "/" in piece and _incomplete_option_tail(piece):
            raw_texts[idx] = _merge_incomplete_option_text(piece, cont_head)
            merged = True
            break
    if not merged:
        raw_texts.append(cont_head)
    primary["raw_texts"] = raw_texts
    primary["combined_text"] = " ".join(text for text in raw_texts if str(text).strip())

    # Drop the continuation head token from neighbor before absorbing prices.
    neighbor_raw = []
    neighbor_ids = []
    neighbor_coords = []
    dropped_head = False
    ids = list(neighbor.get("source_item_ids") or [])
    texts = list(neighbor.get("raw_texts") or [])
    coords = list(neighbor.get("source_coordinates") or [])
    for offset, text in enumerate(texts):
        item_id = ids[offset] if offset < len(ids) else None
        coord = coords[offset] if offset < len(coords) else None
        text_s = str(text or "").strip()
        if not dropped_head and text_s.startswith(cont_head):
            remainder = text_s[len(cont_head) :].strip(" ·,")
            dropped_head = True
            if remainder:
                neighbor_raw.append(remainder)
                if item_id is not None:
                    neighbor_ids.append(item_id)
                if coord is not None:
                    neighbor_coords.append(coord)
            continue
        neighbor_raw.append(text)
        if item_id is not None:
            neighbor_ids.append(item_id)
        if coord is not None:
            neighbor_coords.append(coord)
    neighbor["raw_texts"] = neighbor_raw
    neighbor["source_item_ids"] = neighbor_ids
    neighbor["source_coordinates"] = neighbor_coords
    neighbor["combined_text"] = " ".join(text for text in neighbor_raw if str(text).strip())

    evidence = {
        "primary_row_id": primary["row_id"],
        "absorbed_row_id": neighbor["row_id"],
        "primary_text": primary["combined_text"],
        "absorbed_text": cont_head,
        "reason": "wrapped_option_continuation_merged",
    }
    linked_ids = list(primary.get("linked_band_row_ids") or [])
    linked_ids.append(neighbor["row_id"])
    primary["linked_band_row_ids"] = list(dict.fromkeys(linked_ids))
    evidence_rows = list(primary.get("band_link_evidence") or [])
    evidence_rows.append(evidence)
    primary["band_link_evidence"] = evidence_rows
    primary["review_reasons"] = list(
        dict.fromkeys(
            [
                *list(primary.get("review_reasons") or []),
                "wrapped_option_continuation_merged",
                "adjacent_bands_linked_for_same_product_row",
            ]
        )
    )

    if neighbor.get("source_item_ids"):
        primary["source_item_ids"].extend(neighbor["source_item_ids"])
        primary["raw_texts"].extend(neighbor["raw_texts"])
        primary["source_coordinates"].extend(neighbor["source_coordinates"])
        primary["combined_text"] = " ".join(
            text for text in primary["raw_texts"] if str(text).strip()
        )
        primary["bbox"] = _union_bbox(primary.get("bbox"), neighbor.get("bbox"))

    neighbor["source_item_ids"] = []
    neighbor["raw_texts"] = []
    neighbor["source_coordinates"] = []
    neighbor["combined_text"] = ""
    neighbor["is_product_row_candidate"] = False
    neighbor["row_candidate_status"] = "non_product"
    neighbor["review_required"] = True
    neighbor["review_reasons"] = list(
        dict.fromkeys(
            [
                *list(neighbor.get("review_reasons") or []),
                "absorbed_into_adjacent_product_row",
                "wrapped_option_continuation_merged",
            ]
        )
    )
    neighbor["linked_band_row_ids"] = [primary["row_id"]]
    neighbor["band_link_evidence"] = [evidence]
    neighbor["extraction_confidence"] = "n/a"

    _promote_to_candidate(
        primary,
        extra_reasons=["adjacent_band_link_promoted", "wrapped_option_continuation_merged"],
    )


def _link_adjacent_product_parts(candidates: list[dict[str, Any]]) -> None:
    """Attach neighboring option/price bands onto a name band (same print row).

    Never merges two real name-bearing product rows. A truncated option wrap
    (…/세 + 미롱) is absorbed as continuation. Absorbed bands keep an empty
    shell so item IDs stay unique across the page.
    """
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

        # Self-contained name+price may still have a trailing color/size band.
        # Absorb at most one adjacent option_like band when the primary line has
        # no inline slash options. Parser keeps option bands out of product_name.
        if primary_role == "name_price" and primary["row_candidate_status"] == "candidate":
            if "/" not in (primary.get("combined_text") or ""):
                nxt = index + 1
                if nxt < len(candidates) and candidates[nxt].get("source_item_ids"):
                    neighbor = candidates[nxt]
                    if (
                        _vertically_adjacent(primary, neighbor)
                        and _text_role(neighbor["combined_text"]) == "option_like"
                    ):
                        # Refuse if the following band looks like another product.
                        following = nxt + 1
                        if following < len(candidates) and candidates[following].get(
                            "source_item_ids"
                        ):
                            follow_role = _text_role(
                                candidates[following]["combined_text"]
                            )
                            # option then another option → ambiguous; leave for review
                            if follow_role == "option_like":
                                index += 1
                                continue
                        _absorb_neighbors(primary, [neighbor])
            index += 1
            continue

        absorb_at: list[int] = []
        cursor = index + 1
        got_price = primary_role == "name_price"
        while cursor < len(candidates):
            neighbor = candidates[cursor]
            if not neighbor.get("source_item_ids"):
                break
            if not _vertically_adjacent(primary if not absorb_at else candidates[absorb_at[-1]], neighbor):
                break
            neighbor_role = _text_role(neighbor["combined_text"])
            if neighbor_role in {"name_like", "name_option", "name_price"}:
                # Truncated option wrap: …/그레이/세 + 미롱(+price) → one product row.
                # Continuation often lands as name_price when qty/amount sit on the wrap line.
                if (
                    neighbor_role in {"name_like", "name_price"}
                    and _incomplete_option_tail(primary.get("combined_text") or "")
                    and _looks_like_wrap_continuation(neighbor.get("combined_text") or "")
                ):
                    _absorb_wrap_continuation(primary, neighbor)
                    got_price = got_price or _has_amount(primary.get("combined_text") or "")
                    cursor += 1
                    continue
                # Another physical product row.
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
            # Require price evidence somewhere in the linked group, or keep as
            # review candidate when name+option alone is strong.
            linked = [candidates[i] for i in absorb_at]
            has_price = got_price or any(
                _text_role(row["combined_text"]) == "price_like" for row in linked
            )
            if has_price or primary_role == "name_option":
                _absorb_neighbors(primary, linked)
            elif has_price is False and primary_role == "name_like":
                # Name without price and no absorbable price → leave uncertain
                # unless the name band itself already classified as candidate.
                pass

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


def _vertically_adjacent(upper: Mapping[str, Any], lower: Mapping[str, Any]) -> bool:
    upper_bbox = upper.get("bbox")
    lower_bbox = lower.get("bbox")
    if not _valid_bbox(upper_bbox) or not _valid_bbox(lower_bbox):
        return False
    upper_h = float(upper_bbox[3] - upper_bbox[1])
    lower_h = float(lower_bbox[3] - lower_bbox[1])
    gap = float(lower_bbox[1] - upper_bbox[3])
    # Allow slight overlap or a small gap; reject large jumps (next product block).
    max_gap = max(upper_h, lower_h, 8.0) * 1.35
    if gap > max_gap:
        return False
    if gap < -max(upper_h, lower_h) * 0.55:
        return False
    return True


def _valid_bbox(value: Any) -> bool:
    return (
        isinstance(value, Sequence)
        and not isinstance(value, (str, bytes))
        and len(value) == 4
        and all(isinstance(part, (int, float)) and not isinstance(part, bool) for part in value)
        and float(value[2]) > float(value[0])
        and float(value[3]) > float(value[1])
    )


def _absorb_neighbors(primary: dict[str, Any], neighbors: list[dict[str, Any]]) -> None:
    for neighbor in neighbors:
        if not neighbor.get("source_item_ids"):
            continue
        # Refuse if neighbor also looks like a named product line.
        if _text_role(neighbor["combined_text"]) in {"name_like", "name_option", "name_price"}:
            continue

        evidence = {
            "primary_row_id": primary["row_id"],
            "absorbed_row_id": neighbor["row_id"],
            "primary_text": primary["combined_text"],
            "absorbed_text": neighbor["combined_text"],
            "reason": "adjacent_option_or_price_band",
        }
        linked_ids = list(primary.get("linked_band_row_ids") or [])
        linked_ids.append(neighbor["row_id"])
        primary["linked_band_row_ids"] = list(dict.fromkeys(linked_ids))
        evidence_rows = list(primary.get("band_link_evidence") or [])
        evidence_rows.append(evidence)
        primary["band_link_evidence"] = evidence_rows
        primary["source_item_ids"].extend(neighbor["source_item_ids"])
        primary["raw_texts"].extend(neighbor["raw_texts"])
        primary["source_coordinates"].extend(neighbor["source_coordinates"])
        primary["combined_text"] = " ".join(
            text for text in primary["raw_texts"] if str(text).strip()
        )
        primary["bbox"] = _union_bbox(primary.get("bbox"), neighbor.get("bbox"))
        primary["extraction_confidence"] = "medium"
        primary["review_reasons"] = list(
            dict.fromkeys(
                [
                    *primary["review_reasons"],
                    "adjacent_bands_linked_for_same_product_row",
                    "quantity_price_roles_unconfirmed",
                    "sale_return_context_unconfirmed",
                ]
            )
        )

        neighbor["source_item_ids"] = []
        neighbor["raw_texts"] = []
        neighbor["source_coordinates"] = []
        neighbor["combined_text"] = ""
        neighbor["is_product_row_candidate"] = False
        neighbor["row_candidate_status"] = "non_product"
        neighbor["review_required"] = True
        neighbor_reasons = list(neighbor.get("review_reasons") or [])
        neighbor_reasons.extend(
            [
                "absorbed_into_adjacent_product_row",
                "non_product_classification_requires_review",
            ]
        )
        neighbor["review_reasons"] = list(dict.fromkeys(neighbor_reasons))
        neighbor["linked_band_row_ids"] = [primary["row_id"]]
        neighbor["band_link_evidence"] = [evidence]
        neighbor["extraction_confidence"] = "n/a"

    _promote_to_candidate(
        primary,
        extra_reasons=["adjacent_band_link_promoted"],
    )


def _promote_to_candidate(row: dict[str, Any], *, extra_reasons: list[str]) -> None:
    if not row.get("source_item_ids"):
        return
    row["row_candidate_status"] = "candidate"
    row["is_product_row_candidate"] = True
    row["review_required"] = True
    reasons = list(row.get("review_reasons") or [])
    reasons.append("candidate_not_confirmed_as_product_row")
    reasons.extend(extra_reasons)
    row["review_reasons"] = list(dict.fromkeys(reasons))
    if row.get("extraction_confidence") == "low":
        row["extraction_confidence"] = "medium"


def _union_bbox(left: Any, right: Any) -> list[float] | None:
    if not _valid_bbox(left):
        return deepcopy(right) if _valid_bbox(right) else None
    if not _valid_bbox(right):
        return [float(left[0]), float(left[1]), float(left[2]), float(left[3])]
    return [
        float(min(left[0], right[0])),
        float(min(left[1], right[1])),
        float(max(left[2], right[2])),
        float(max(left[3], right[3])),
    ]


def _mark_overlapping_bands(candidates: list[dict[str, Any]]) -> None:
    for index, candidate in enumerate(candidates):
        bbox = candidate["bbox"]
        if bbox is None:
            continue
        for other in candidates[index + 1 :]:
            other_bbox = other["bbox"]
            if other_bbox is None:
                continue
            vertical_overlap = min(bbox[3], other_bbox[3]) - max(bbox[1], other_bbox[1])
            if vertical_overlap > 0:
                for row in (candidate, other):
                    if "overlapping_band_bboxes" not in row["review_reasons"]:
                        row["review_reasons"].append("overlapping_band_bboxes")
