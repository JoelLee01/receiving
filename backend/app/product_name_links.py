"""Supplier-scoped OCR product-name → order product-name learning.

Example: 이레 / 루즈핏라운드넥원피스 → LE2326
Never propagates across suppliers. Conflicts stay unresolved (safe).
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from .product_field_memory import MemoryPath, _norm


BackendPath = Path(__file__).resolve().parents[1]
NameLinksPath = MemoryPath / "product-name-links.json"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def load_product_name_links() -> dict[str, Any]:
    if NameLinksPath.is_file():
        return json.loads(NameLinksPath.read_text(encoding="utf-8"))
    return {"version": 1, "updated_at": None, "links": []}


def _save_product_name_links(payload: dict[str, Any]) -> dict[str, Any]:
    payload["updated_at"] = _now()
    NameLinksPath.parent.mkdir(parents=True, exist_ok=True)
    temporary = NameLinksPath.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(NameLinksPath)
    return payload


def lookup_product_name_link(
    *,
    supplier: str | None,
    ocr_product_name: str | None,
) -> dict[str, Any] | None:
    supplier_n = _norm(supplier)
    name_n = _norm(ocr_product_name)
    if not supplier_n or not name_n:
        return None
    hits = [
        link
        for link in load_product_name_links().get("links") or []
        if not link.get("disabled")
        and _norm(link.get("supplier")) == supplier_n
        and _norm(link.get("ocr_product_name")) == name_n
    ]
    if len(hits) != 1:
        return None
    # Ambiguous if same OCR name maps to different order names historically.
    order_names = {
        _norm(link.get("order_product_name"))
        for link in hits
        if _norm(link.get("order_product_name"))
    }
    if len(order_names) != 1:
        return None
    return hits[0]


def upsert_product_name_link(
    *,
    supplier: str | None,
    ocr_product_name: str | None,
    order_product_name: str | None,
) -> dict[str, Any]:
    """Store supplier-scoped OCR name → order name. Conflict → no overwrite."""
    supplier_n = str(supplier or "").strip()
    ocr_name = str(ocr_product_name or "").strip()
    order_name = str(order_product_name or "").strip()
    if not supplier_n or not ocr_name or not order_name:
        return {"status": "skipped", "reason": "incomplete"}
    if _norm(ocr_name) == _norm(order_name):
        return {"status": "skipped", "reason": "identical_names"}

    store = load_product_name_links()
    links = list(store.get("links") or [])
    existing = next(
        (
            link
            for link in links
            if _norm(link.get("supplier")) == _norm(supplier_n)
            and _norm(link.get("ocr_product_name")) == _norm(ocr_name)
        ),
        None,
    )
    if existing:
        if _norm(existing.get("order_product_name")) != _norm(order_name):
            return {
                "status": "conflict",
                "existing": existing,
                "proposed": order_name,
            }
        existing["use_count"] = int(existing.get("use_count") or 0) + 1
        existing["updated_at"] = _now()
        store["links"] = links
        _save_product_name_links(store)
        return {"status": "reused", "link": existing}

    link = {
        "id": str(uuid.uuid4()),
        "supplier": supplier_n,
        "ocr_product_name": ocr_name,
        "order_product_name": order_name,
        "created_at": _now(),
        "updated_at": _now(),
        "use_count": 1,
    }
    links.append(link)
    store["links"] = links
    _save_product_name_links(store)
    return {"status": "saved", "link": link}


def group_repeat_review_rows(matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bundle review/unmatched rows that share supplier + OCR product name.

    Safe for UI batch confirm only when a single distinct order candidate product
    appears across the group (caller still validates options).
    """
    buckets: dict[str, list[dict[str, Any]]] = {}
    for item in matches:
        if item.get("status") not in {"review_required", "unmatched"}:
            continue
        ocr = item.get("ocr_product") or {}
        supplier = str(ocr.get("supplier") or "").strip()
        name = str(ocr.get("product_name") or "").strip()
        if not supplier or not name:
            continue
        key = f"{_norm(supplier)}::{_norm(name)}"
        buckets.setdefault(key, []).append(item)

    groups: list[dict[str, Any]] = []
    for key, items in buckets.items():
        if len(items) < 2:
            continue
        ocr0 = items[0].get("ocr_product") or {}
        order_names = sorted(
            {
                str((m.get("order_row") or {}).get("product_name") or "").strip()
                for m in items
                if (m.get("order_row") or {}).get("product_name")
            }
        )
        cand_names: set[str] = set()
        for m in items:
            for cand in m.get("candidate_order_rows") or []:
                n = str(cand.get("product_name") or "").strip()
                if n:
                    cand_names.add(n)
        batch_safe = len(order_names) <= 1 and len(cand_names) <= 1
        groups.append(
            {
                "key": key,
                "supplier": ocr0.get("supplier"),
                "ocr_product_name": ocr0.get("product_name"),
                "row_count": len(items),
                "match_ids": [m.get("match_id") for m in items],
                "statuses": [m.get("status") for m in items],
                "batch_confirm_safe": batch_safe,
                "distinct_order_product_names": sorted(cand_names or order_names),
            }
        )
    groups.sort(key=lambda g: -int(g["row_count"]))
    return groups
