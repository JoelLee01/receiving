from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any


from .learning_store import LearningMemoryPath, ensure_learning_store

BackendPath = Path(__file__).resolve().parents[1]
ensure_learning_store()
MemoryPath = LearningMemoryPath
MemoryIndexPath = MemoryPath / "memory.json"
MemoryPath.mkdir(parents=True, exist_ok=True)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _norm(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace(" ", "").replace("\u3000", "")
    text = re.sub(r"[^\w가-힣]+", "", text, flags=re.UNICODE)
    return text.casefold().strip()


def _memory_key(supplier: str | None, product_name: str | None) -> str:
    return f"{_norm(supplier)}::{_norm(product_name)}"


def load_memory_store() -> dict[str, Any]:
    if not MemoryIndexPath.is_file():
        return {"version": 1, "updated_at": None, "entries": []}
    return json.loads(MemoryIndexPath.read_text(encoding="utf-8"))


def _save_memory_store(store: dict[str, Any]) -> dict[str, Any]:
    store["updated_at"] = _now()
    temporary = MemoryIndexPath.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(MemoryIndexPath)
    return store


def upsert_field_memory(
    *,
    supplier: str | None,
    product_name: str | None,
    color: Any = None,
    size: Any = None,
    quantity: Any = None,
    row_type: str | None = None,
) -> dict[str, Any]:
    """Persist operator corrections for later reuse on the same supplier+product."""
    key = _memory_key(supplier, product_name)
    if not key or key == "::":
        return {"status": "skipped", "reason": "supplier_or_product_missing"}

    store = load_memory_store()
    entries = list(store.get("entries") or [])
    target = next((entry for entry in entries if entry.get("key") == key), None)
    if target is None:
        target = {
            "id": str(uuid.uuid4()),
            "key": key,
            "supplier": supplier,
            "product_name": product_name,
            "color": None,
            "size": None,
            "quantity": None,
            "row_type": None,
            "created_at": _now(),
            "updated_at": _now(),
            "use_count": 0,
        }
        entries.append(target)

    if color not in (None, ""):
        target["color"] = color
    if size not in (None, ""):
        target["size"] = size
    if quantity is not None and quantity != "":
        target["quantity"] = quantity
    if row_type in {"sale", "return", "exchange"}:
        target["row_type"] = row_type
    target["supplier"] = supplier or target.get("supplier")
    target["product_name"] = product_name or target.get("product_name")
    target["updated_at"] = _now()
    store["entries"] = entries
    _save_memory_store(store)
    return {"status": "saved", "entry": target}


def lookup_field_memory(
    *,
    supplier: str | None,
    product_name: str | None,
) -> dict[str, Any] | None:
    key = _memory_key(supplier, product_name)
    if not key or key == "::":
        return None
    store = load_memory_store()
    for entry in store.get("entries") or []:
        if entry.get("key") == key:
            return entry
    return None


def apply_memory_to_fields(
    *,
    fields: dict[str, Any] | None,
    supplier: str | None,
    product_name: str | None,
    row_type: str | None = None,
) -> tuple[dict[str, Any] | None, str | None, list[str]]:
    """Fill missing printed fields from local memory. Does not override extracted values."""
    if not isinstance(fields, dict):
        return fields, row_type, []
    memory = lookup_field_memory(supplier=supplier, product_name=product_name)
    if not memory:
        # Try product name from fields if caller lacked it.
        name = product_name or (fields.get("product_name") or {}).get("value")
        memory = lookup_field_memory(supplier=supplier, product_name=name)
    if not memory:
        return fields, row_type, []

    updated = {key: dict(value) if isinstance(value, dict) else value for key, value in fields.items()}
    applied: list[str] = []
    for field_name in ("color", "size", "quantity"):
        current = updated.get(field_name) if isinstance(updated.get(field_name), dict) else None
        mem_value = memory.get(field_name)
        if mem_value in (None, ""):
            continue
        # Never override OCR-provided values (including uncertain). Product-level
        # memory storing one color (e.g. 루리「아」) was wiping /검/ and /회/
        # rows so multiple janggi lines collapsed onto 백메란지 (qty 2+2=4).
        if current and current.get("value") not in (None, ""):
            continue
        updated[field_name] = {
            "value": mem_value,
            "status": "extracted",
            "evidence": [],
            "reasons": ["applied_from_local_product_memory"],
            "origin": "memory",
        }
        applied.append(field_name)

    next_row_type = row_type
    if (not row_type or row_type == "unknown") and memory.get("row_type") in {
        "sale",
        "return",
        "exchange",
    }:
        next_row_type = memory["row_type"]
        applied.append("row_type")

    if applied:
        store = load_memory_store()
        for entry in store.get("entries") or []:
            if entry.get("id") == memory.get("id"):
                entry["use_count"] = int(entry.get("use_count") or 0) + 1
                entry["updated_at"] = _now()
                break
        _save_memory_store(store)

    return updated, next_row_type, applied
