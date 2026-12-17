from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .order_excel import get_order_workbook
from .receiving_export import ExportsPath


BackendPath = Path(__file__).resolve().parents[1]
PipelinePath = BackendPath / "storage" / "results" / "auto-pipelines"


def _export_ready(export_id: str | None) -> bool:
    if not export_id:
        return False
    directory = ExportsPath / export_id
    if not directory.is_dir():
        return False
    required = (
        "입고엑셀.csv",
        "완료엑셀.xlsx",
        "교환차감리스트.csv",
        "미송확인필요거래처.csv",
        "처리결과요약.json",
    )
    return all((directory / name).is_file() for name in required)


def _order_filename(order_id: str | None) -> str | None:
    if not order_id:
        return None
    try:
        order = get_order_workbook(order_id)
    except (FileNotFoundError, ValueError, OSError):
        return None
    return order.get("filename")


def _supplier_summary(data: dict[str, Any]) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for bucket in (data.get("exceptions") or [], data.get("csv_skipped") or []):
        for item in bucket:
            supplier = str(item.get("supplier") or "").strip()
            if not supplier or supplier in seen:
                continue
            seen.add(supplier)
            names.append(supplier)
            if len(names) >= 8:
                return names
    return names


def _pipeline_sort_key(path: Path, data: dict[str, Any] | None = None) -> tuple[str, float]:
    created = ""
    if data is not None:
        created = str(data.get("created_at") or "")
    else:
        try:
            created = str(json.loads(path.read_text(encoding="utf-8")).get("created_at") or "")
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            created = ""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    return (created, mtime)


def load_pipeline(pipeline_id: str) -> dict[str, Any]:
    """Load a full auto-pipeline JSON by id (Local-first workbench restore)."""
    safe_id = Path(str(pipeline_id)).name
    path = PipelinePath / f"{safe_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"처리 이력을 찾을 수 없습니다: {safe_id}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise FileNotFoundError(f"처리 이력을 찾을 수 없습니다: {safe_id}")
    export_id = data.get("export_id") or (data.get("export") or {}).get("export_id")
    data.setdefault("pipeline_id", safe_id)
    data["export_id"] = export_id
    if export_id and not data.get("export"):
        data["export"] = {"export_id": export_id}
    return data


def get_latest_pipeline() -> dict[str, Any] | None:
    """Return the newest auto-pipeline payload, or None when history is empty."""
    ranked: list[tuple[tuple[str, float], Path]] = []
    for path in PipelinePath.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            ranked.append((_pipeline_sort_key(path, data), path))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            continue
    if not ranked:
        return None
    ranked.sort(key=lambda item: item[0], reverse=True)
    payload = load_pipeline(ranked[0][1].stem)
    payload["order_filename"] = _order_filename(payload.get("order_id"))
    return payload


def list_processing_history(*, limit: int = 40) -> dict[str, Any]:
    """Build history from existing local pipeline JSON (read-only, no schema migration)."""
    ranked: list[tuple[tuple[str, float], Path, dict[str, Any]]] = []
    for path in PipelinePath.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            ranked.append((_pipeline_sort_key(path, data), path, data))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            continue

    ranked.sort(key=lambda item: item[0], reverse=True)
    selected = ranked[: max(1, min(limit, 100))] if ranked else []

    items: list[dict[str, Any]] = []
    for _key, path, data in selected:
        summary = data.get("summary") or {}
        match = data.get("match") or {}
        document_ids = list(match.get("document_ids") or data.get("document_ids") or [])
        export_id = data.get("export_id") or (data.get("export") or {}).get("export_id")
        items.append(
            {
                "pipeline_id": data.get("pipeline_id") or path.stem,
                "created_at": data.get("created_at"),
                "order_id": data.get("order_id"),
                "order_filename": _order_filename(data.get("order_id")),
                "match_run_id": data.get("match_run_id"),
                "receiving_run_id": data.get("receiving_run_id"),
                "export_id": export_id,
                "download_ready": _export_ready(export_id),
                "document_count": len(document_ids),
                "suppliers": _supplier_summary(data),
                "janggi_product_rows": summary.get("janggi_product_rows")
                or summary.get("ocr_product_rows"),
                "janggi_linked_to_order": summary.get("janggi_linked_to_order")
                or summary.get("auto_matched_order_rows"),
                "receivable_lines": summary.get("receivable_lines"),
                "exception_count": summary.get("exception_review_lines")
                or summary.get("exception_count"),
                "received_qty_total": summary.get("received_qty_total"),
                "exchange_count": summary.get("exchange_count"),
                "missing_qty_total": summary.get("missing_qty_total"),
            }
        )

    return {
        "source": "local_auto_pipelines",
        "count": len(items),
        "items": items,
        "notes": [
            "기존 auto-pipelines JSON을 읽어 구성합니다. storage 경로/스키마는 변경하지 않았습니다.",
            "장끼 개별 파일명 목록은 파이프라인에 항상 저장되지 않아 document_count·거래처 샘플로 표시합니다.",
        ],
    }
