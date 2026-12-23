from __future__ import annotations

import re
from typing import Any


# Canonical Korean color <- OCR / order aliases (casefold keys).
COLOR_ALIASES: dict[str, str] = {
    # English
    "black": "블랙",
    "blk": "블랙",
    "bk": "블랙",
    "white": "화이트",
    "wht": "화이트",
    "wh": "화이트",
    "beige": "베이지",
    "be": "베이지",
    "pink": "핑크",
    "pk": "핑크",
    "navy": "네이비",
    "nv": "네이비",
    "gray": "그레이",
    "grey": "그레이",
    "gr": "그레이",
    "gy": "그레이",
    "gry": "그레이",
    "brown": "브라운",
    "br": "브라운",
    "ivory": "아이보리",
    "iv": "아이보리",
    "cream": "크림",
    "blue": "블루",
    "bl": "블루",
    "red": "레드",
    "rd": "레드",
    "green": "그린",
    "gn": "그린",
    "yellow": "옐로우",
    "purple": "퍼플",
    "violet": "퍼플",
    "lavender": "라벤더",
    "orange": "오렌지",
    "khaki": "카키",
    "ch": "차콜",
    "charcoal": "차콜",
    "mocha": "모카",
    # Korean full / variants
    "검정": "블랙",
    "검은색": "블랙",
    "블랙": "블랙",
    "블래": "블랙",
    "볼랙": "블랙",  # common OCR misread of 블랙
    # 먹색 ≈ 차콜 on wholesale slips (아미 타임후드치마SET/먹색 ↔ 주문 차콜).
    "먹색": "차콜",
    "먹": "차콜",
    "흰": "화이트",
    "흰색": "화이트",
    "화이트": "화이트",
    "백색": "화이트",
    "백염": "화이트",
    "베이지": "베이지",
    "핑크": "핑크",
    "네이비": "네이비",
    "곤색": "네이비",
    "그레이": "그레이",
    "회색": "그레이",
    "회": "그레이",
    "브라운": "브라운",
    "아이보리": "아이보리",
    "크림": "크림",
    "블루": "블루",
    "레드": "레드",
    "그린": "그린",
    "카키": "카키",
    "카키브라운": "카키브라운",
    "라벤더": "라벤더",
    "소라": "소라",
    "오트밀": "오트밀",
    "연베이지": "연베이지",
    "연핑크": "연핑크",
    "블랙크림": "블랙크림",
    "카키베이지": "카키베이지",
    "모카": "모카",
    "차콜": "차콜",
    "밤색": "브라운",
    "퍼플": "퍼플",
    "보라": "퍼플",
    "보라색": "퍼플",
    "파스텔퍼플": "퍼플",
    "파스템퍼플": "퍼플",
    "파스텔보라": "퍼플",
    # Keep cream/white and dark-brown/brown as distinct canonicals (never merge).
    "크림색": "크림",
    # Truncated OCR fragments common on jangggi forms
    "검": "블랙",
    "블": "블랙",
    "블ㄹ": "블랙",
    "블랙": "블랙",
    "베": "베이지",
    "아": "아이보리",
    "아이": "아이보리",
    "아어": "아이보리",  # 재미주 등: 아이보리 OCR이 아어로 잘림
    "오트": "오트밀",
    "밤": "브라운",
    # Compound abbreviations
    "dbe": "다크베이지",
    "d/be": "다크베이지",
    "darkbeige": "다크베이지",
    "다크베이지": "다크베이지",
    "다크브라운": "다크브라운",
    "딥브라운": "딥브라운",
    "다크브라문": "다크브라운",  # OCR typo (운→문)
    "darkbrown": "다크브라운",
    "dkbr": "다크브라운",
    "d/br": "다크브라운",
    "dbr": "다크브라운",
}

_CODE_STRIP = re.compile(r"[\(\[\{].*?[\)\]\}]")
_NON_COLOR = re.compile(r"[^\w가-힣/]+", re.UNICODE)


def normalize_color_key(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace(" ", "").replace("\u3000", "")
    text = _CODE_STRIP.sub("", text)
    text = _NON_COLOR.sub("", text)
    return text.casefold().strip()


def resolve_color(value: Any) -> str | None:
    """Map an OCR/order color token to a canonical Korean color, if known."""
    key = normalize_color_key(value)
    if not key:
        return None
    hit = _lookup_color_key(key)
    if hit:
        return hit
    # BK블랙 / BKBLACK / BLACK블랙 — strip leading BK / BLK code then resolve.
    for prefix in ("bk", "blk", "black"):
        if key.startswith(prefix) and len(key) > len(prefix):
            rest = _lookup_color_key(key[len(prefix) :])
            if rest:
                return rest
    # Trailing BK after korean color: 블랙bk
    for suffix in ("bk", "blk", "black"):
        if key.endswith(suffix) and len(key) > len(suffix):
            rest = _lookup_color_key(key[: -len(suffix)])
            if rest:
                return rest
    return None


def _lookup_color_key(key: str) -> str | None:
    if key in COLOR_ALIASES:
        return COLOR_ALIASES[key]
    compact = key.replace("/", "")
    if compact in COLOR_ALIASES:
        return COLOR_ALIASES[compact]
    for canonical in set(COLOR_ALIASES.values()):
        if key == canonical.casefold():
            return canonical
    return None


def color_match_key(value: Any) -> str:
    """Normalized key for order↔OCR color comparison."""
    resolved = resolve_color(value)
    if resolved:
        return normalize_color_key(resolved)
    return normalize_color_key(value)
