from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any


from .learning_store import LearningAliasPath, ensure_learning_store

BackendPath = Path(__file__).resolve().parents[1]
ensure_learning_store()
AliasPath = LearningAliasPath
AliasIndexPath = AliasPath / "aliases.json"
AliasPath.mkdir(parents=True, exist_ok=True)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def strip_supplier_scan_suffix(value: str) -> str:
    """Drop multi-page scan tails: 깜장콩1 / 깜장콩_2 / 깜장콩 (2) → 깜장콩."""
    text = str(value or "").strip()
    if not text:
        return ""
    stripped = re.sub(r"[\s_\-]*\(?\d{1,2}\)?$", "", text).strip()
    return stripped if len(stripped) >= 2 else text


def normalize_supplier_name(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\u3000", " ")
    text = re.sub(r"\s+", "", text)
    text = strip_supplier_scan_suffix(text)
    return text.casefold().strip()


# 장끼 파일명이 짧은 상호(키키)이고 발주는 키키샵인 경우 등.
_SUPPLIER_SOFT_SUFFIXES = (
    "shop",
    "store",
    "mall",
    "샵",
    "스토어",
    "몰",
    "도매",
    "의류",
)


def supplier_core_name(value: Any) -> str:
    """Normalize then drop soft retail suffixes (키키샵 → 키키)."""
    text = normalize_supplier_name(value)
    if not text:
        return ""
    changed = True
    while changed and len(text) > 2:
        changed = False
        for suffix in _SUPPLIER_SOFT_SUFFIXES:
            if text.endswith(suffix) and len(text) - len(suffix) >= 2:
                text = text[: -len(suffix)]
                changed = True
                break
    return text


def suppliers_name_similar(left: Any, right: Any) -> bool:
    """Fuzzy janggi↔order supplier match without requiring a saved alias.

    Safe rules: exact, soft-suffix stem equal, or unique-ish prefix/suffix
    containment (키키↔키키샵). Blocks very short accidental hits (에스↔에스앤에스샵).
    """
    left_key = normalize_supplier_name(left)
    right_key = normalize_supplier_name(right)
    if not left_key or not right_key:
        return False
    if left_key == right_key:
        return True
    left_core = supplier_core_name(left_key)
    right_core = supplier_core_name(right_key)
    if left_core and right_core and left_core == right_core:
        return True

    def _containment_ok(short: str, long: str) -> bool:
        if len(short) < 2 or len(long) <= len(short):
            return False
        if not (long.startswith(short) or long.endswith(short)):
            return False
        # Short 2-char stems need ≥50% coverage (키키/키키샵 ok, 에스/에스앤에스샵 no).
        if len(short) < 3 and (len(short) / len(long)) < 0.5:
            return False
        return True

    pairs = (
        (left_key, right_key),
        (left_core, right_core),
        (left_core, right_key),
        (left_key, right_core),
    )
    for a, b in pairs:
        if not a or not b:
            continue
        short, long = (a, b) if len(a) <= len(b) else (b, a)
        if _containment_ok(short, long):
            return True
    return False


# Combined janggi filenames / OCR labels: "버튼,깜장콩.pdf", "A/B", "A·B"
_COMPOUND_SUPPLIER_SPLIT = re.compile(r"[,，/／|·∙・、]+")


def split_supplier_parts(value: Any) -> list[str]:
    """Split compound supplier labels into individual names (order preserved)."""
    text = "" if value is None else str(value).strip()
    if not text:
        return []
    text = re.sub(r"\.pdf$", "", text, flags=re.IGNORECASE).strip()
    if not text:
        return []
    parts = [part.strip() for part in _COMPOUND_SUPPLIER_SPLIT.split(text) if part.strip()]
    if not parts:
        return [text]
    seen: set[str] = set()
    out: list[str] = []
    for part in parts:
        key = normalize_supplier_name(part)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(part)
    return out or [text]


def suppliers_match_scope(
    ocr_supplier: Any,
    order_supplier: Any,
    store: dict[str, Any] | None = None,
) -> bool:
    """True if any compound OCR supplier part matches the order supplier."""
    parts = split_supplier_parts(ocr_supplier)
    if not parts:
        return False
    data = store or load_alias_store()
    return any(suppliers_equivalent(part, order_supplier, data) for part in parts)


def _empty_store() -> dict[str, Any]:
    return {"updated_at": None, "entries": []}


def load_alias_store() -> dict[str, Any]:
    if not AliasIndexPath.is_file():
        return _empty_store()
    return json.loads(AliasIndexPath.read_text(encoding="utf-8"))


def _save_alias_store(store: dict[str, Any]) -> dict[str, Any]:
    store["updated_at"] = _now()
    temporary = AliasIndexPath.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(AliasIndexPath)
    return store


def list_aliases() -> list[dict[str, Any]]:
    return list(load_alias_store().get("entries") or [])


def resolve_canonical_supplier(name: Any, store: dict[str, Any] | None = None) -> str | None:
    """Return canonical order-supplier key for a display/OCR/order name."""
    if name is None or str(name).strip() == "":
        return None
    data = store or load_alias_store()
    key = normalize_supplier_name(name)
    if not key:
        return None
    for entry in data.get("entries") or []:
        if entry.get("status") != "confirmed":
            continue
        canonical = entry.get("order_supplier")
        names = [canonical, *(entry.get("aliases") or [])]
        for candidate in names:
            if normalize_supplier_name(candidate) == key:
                return str(canonical)
    return str(name).strip()


def suppliers_equivalent(left: Any, right: Any, store: dict[str, Any] | None = None) -> bool:
    left_key = normalize_supplier_name(left)
    right_key = normalize_supplier_name(right)
    if not left_key or not right_key:
        return False
    if left_key == right_key:
        return True
    if suppliers_name_similar(left_key, right_key):
        return True
    data = store or load_alias_store()
    left_canonical = resolve_canonical_supplier(left, data)
    right_canonical = resolve_canonical_supplier(right, data)
    if left_canonical is None or right_canonical is None:
        return False
    if normalize_supplier_name(left_canonical) == normalize_supplier_name(right_canonical):
        return True
    return suppliers_name_similar(left_canonical, right_canonical)


def unique_similar_order_supplier(
    ocr_supplier: Any,
    order_suppliers: list[str] | set[str],
    store: dict[str, Any] | None = None,
) -> str | None:
    """Return the single order supplier that fuzzy-matches a janggi/OCR name."""
    needle = str(ocr_supplier or "").strip()
    if not needle:
        return None
    data = store or load_alias_store()
    hits: list[str] = []
    seen: set[str] = set()
    for order_supplier in order_suppliers:
        name = str(order_supplier or "").strip()
        if not name:
            continue
        key = normalize_supplier_name(name)
        if not key or key in seen:
            continue
        if suppliers_equivalent(needle, name, data):
            seen.add(key)
            hits.append(name)
    if len(hits) == 1:
        return hits[0]
    return None


def upsert_alias(
    *,
    order_supplier: str,
    alias: str,
    confirm: bool = True,
) -> dict[str, Any]:
    order_name = str(order_supplier or "").strip()
    alias_name = str(alias or "").strip()
    if not order_name or not alias_name:
        raise ValueError("발주 공급처명과 별칭을 모두 입력하세요.")

    order_key = normalize_supplier_name(order_name)
    alias_key = normalize_supplier_name(alias_name)
    if not order_key or not alias_key:
        raise ValueError("유효한 거래처명이 아닙니다.")

    store = load_alias_store()
    entries: list[dict[str, Any]] = list(store.get("entries") or [])

    # Repair inverted soft aliases: entry order=키키 aliases=[키키샵] while
    # the real order sheet name is 키키샵 and janggi says 키키.
    repaired: list[dict[str, Any]] = []
    for entry in entries:
        if entry.get("status") != "confirmed":
            repaired.append(entry)
            continue
        existing_order = str(entry.get("order_supplier") or "").strip()
        aliases = [str(item).strip() for item in (entry.get("aliases") or []) if str(item).strip()]
        if (
            normalize_supplier_name(existing_order) == alias_key
            and any(normalize_supplier_name(item) == order_key for item in aliases)
            and suppliers_name_similar(existing_order, order_name)
        ):
            entry = {
                **entry,
                "order_supplier": order_name,
                "aliases": [
                    existing_order,
                    *[
                        item
                        for item in aliases
                        if normalize_supplier_name(item) != order_key
                        and normalize_supplier_name(item) != alias_key
                    ],
                ],
                "updated_at": _now(),
                "reasons": list(
                    dict.fromkeys([*(entry.get("reasons") or []), "repaired_inverted_soft_alias"])
                ),
            }
        repaired.append(entry)
    entries = repaired

    # Detect conflicts: alias already linked to a different confirmed order supplier.
    conflicts: list[dict[str, Any]] = []
    for entry in entries:
        if entry.get("status") != "confirmed":
            continue
        existing_order = str(entry.get("order_supplier") or "")
        if normalize_supplier_name(existing_order) == order_key:
            continue
        names = [existing_order, *(entry.get("aliases") or [])]
        if any(normalize_supplier_name(item) == alias_key for item in names):
            # Soft janggi↔order pair already covered by similarity — fold in.
            if suppliers_name_similar(existing_order, order_name):
                continue
            conflicts.append(
                {
                    "alias": alias_name,
                    "existing_order_supplier": existing_order,
                    "requested_order_supplier": order_name,
                    "entry_id": entry.get("entry_id"),
                }
            )
    if conflicts and not confirm:
        return {
            "status": "conflict",
            "conflicts": conflicts,
            "entries": entries,
        }
    if conflicts and confirm:
        # Do not auto-merge different suppliers; mark as review required instead.
        review_entry = {
            "entry_id": str(uuid.uuid4()),
            "order_supplier": order_name,
            "aliases": [alias_name],
            "status": "review_required",
            "reasons": ["alias_conflict_with_existing_supplier"],
            "conflicts": conflicts,
            "created_at": _now(),
            "updated_at": _now(),
        }
        entries.append(review_entry)
        store["entries"] = entries
        _save_alias_store(store)
        return {
            "status": "review_required",
            "entry": review_entry,
            "conflicts": conflicts,
            "entries": entries,
        }

    target = next(
        (
            entry
            for entry in entries
            if entry.get("status") == "confirmed"
            and normalize_supplier_name(entry.get("order_supplier")) == order_key
        ),
        None,
    )
    if target is None:
        target = {
            "entry_id": str(uuid.uuid4()),
            "order_supplier": order_name,
            "aliases": [],
            "status": "confirmed",
            "reasons": [],
            "created_at": _now(),
            "updated_at": _now(),
        }
        entries.append(target)

    aliases = list(target.get("aliases") or [])
    if alias_key != order_key and not any(normalize_supplier_name(item) == alias_key for item in aliases):
        aliases.append(alias_name)
    target["aliases"] = aliases
    target["order_supplier"] = order_name
    target["status"] = "confirmed"
    target["updated_at"] = _now()
    store["entries"] = entries
    _save_alias_store(store)
    return {"status": "confirmed", "entry": target, "entries": entries}


def delete_alias_entry(entry_id: str) -> dict[str, Any]:
    store = load_alias_store()
    entries = [entry for entry in store.get("entries") or [] if entry.get("entry_id") != entry_id]
    if len(entries) == len(store.get("entries") or []):
        raise FileNotFoundError("별칭 항목을 찾을 수 없습니다.")
    store["entries"] = entries
    _save_alias_store(store)
    return {"entries": entries}
