"""Reset test/work session data while preserving learning store."""

from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .learning_store import (
    LearningPath,
    SESSION_PRESERVE_NOTES,
    SESSION_TEMP_NOTES,
    ensure_learning_store,
    learning_status,
)
from .pdf_content_index import rebuild_content_index
from .vault_purge import DELETE_NOTES, preview_vault_purge, purge_all_vault


BackendPath = Path(__file__).resolve().parents[1]
StoragePath = BackendPath / "storage"

PRESERVE_NOTES = SESSION_PRESERVE_NOTES

EXTRA_DELETE_NOTES = [
    "발주 엑셀 업로드본·작업대 수정 (storage/orders)",
    "auto-pipelines 세션 처리 이력",
    "exports 임시 결과 파일",
    "order-matches / receiving 계산 결과",
    "ocr-batches / ocr-edits 작업 기록",
]


def _rmtree(path: Path, failures: list[dict[str, str]]) -> int:
    if not path.exists():
        return 0
    try:
        if path.is_file():
            path.unlink()
            return 1
        count = sum(1 for _ in path.rglob("*") if _.is_file())
        shutil.rmtree(path)
        path.mkdir(parents=True, exist_ok=True)
        return count
    except OSError as exc:
        failures.append({"path": str(path), "error": str(exc)})
        return 0


def preview_test_reset(
    *,
    originals_path: Path,
    zip_uploads_path: Path,
) -> dict[str, Any]:
    ensure_learning_store()
    vault = preview_vault_purge(
        originals_path=originals_path,
        zip_uploads_path=zip_uploads_path,
    )
    results = StoragePath / "results"
    counts = {
        "orders": len(list((StoragePath / "orders" / "originals").glob("*__*.xls*")))
        if (StoragePath / "orders" / "originals").exists()
        else 0,
        "pipelines": len(list((results / "auto-pipelines").glob("*.json")))
        if (results / "auto-pipelines").exists()
        else 0,
        "exports": len(list((results / "exports").iterdir())) if (results / "exports").exists() else 0,
        "order_matches": len(list((results / "order-matches").glob("*.json")))
        if (results / "order-matches").exists()
        else 0,
        "receiving": len(list((results / "receiving").glob("*.json")))
        if (results / "receiving").exists()
        else 0,
        "ocr_batches": len(list((results / "ocr-batches").glob("*.json")))
        if (results / "ocr-batches").exists()
        else 0,
    }
    return {
        **vault,
        "mode": "test_session",
        "extra_counts": counts,
        "learning": learning_status(),
        "will_delete": list(dict.fromkeys(list(vault.get("will_delete") or []) + SESSION_TEMP_NOTES + EXTRA_DELETE_NOTES)),
        "will_preserve": PRESERVE_NOTES,
    }


def reset_test_data(
    *,
    originals_path: Path,
    zip_uploads_path: Path,
    rendered_path: Path,
    preprocessed_path: Path,
) -> dict[str, Any]:
    """Clear temporary session work data. Never touches storage/learning."""
    ensure_learning_store()
    failures: list[dict[str, str]] = []
    vault = purge_all_vault(
        originals_path=originals_path,
        zip_uploads_path=zip_uploads_path,
        rendered_path=rendered_path,
        preprocessed_path=preprocessed_path,
    )
    failures.extend(vault.get("failures") or [])

    results = StoragePath / "results"
    # Wipe independent trees in parallel — sequential rmtree felt slow on large OCR caches.
    wipe_targets: list[tuple[str, Path]] = [
        ("orders_originals", StoragePath / "orders" / "originals"),
        ("orders_index", StoragePath / "orders" / "index"),
        ("orders_worksheets", StoragePath / "orders" / "worksheets"),
        ("auto_pipelines", results / "auto-pipelines"),
        ("exports", results / "exports"),
        ("order_matches", results / "order-matches"),
        ("receiving", results / "receiving"),
        ("ocr_batches", results / "ocr-batches"),
        ("ocr_edits", results / "ocr-edits"),
        ("ocr_results", results / "ocr"),
        ("ocr_reviews", results / "ocr-reviews"),
        ("ocr_structures", results / "ocr-structures"),
        ("ocr_status", results / "ocr-status"),
        ("temporary", StoragePath / "temporary" / "rendered"),
    ]
    removed_counts: dict[str, int] = {}
    local_failures: list[dict[str, str]] = []

    def _wipe_one(item: tuple[str, Path]) -> tuple[str, int, list[dict[str, str]]]:
        key, path = item
        local: list[dict[str, str]] = []
        count = _rmtree(path, local)
        return key, count, local

    with ThreadPoolExecutor(max_workers=min(8, len(wipe_targets))) as pool:
        for key, count, local in pool.map(_wipe_one, wipe_targets):
            removed_counts[key] = count
            local_failures.extend(local)
    failures.extend(local_failures)
    removed = {
        "orders": int(removed_counts.get("orders_originals", 0))
        + int(removed_counts.get("orders_index", 0)),
        "auto_pipelines": int(removed_counts.get("auto_pipelines", 0)),
        "exports": int(removed_counts.get("exports", 0)),
        "order_matches": int(removed_counts.get("order_matches", 0)),
        "receiving": int(removed_counts.get("receiving", 0)),
        "ocr_batches": int(removed_counts.get("ocr_batches", 0)),
        "ocr_edits": int(removed_counts.get("ocr_edits", 0)),
        "ocr_results": int(removed_counts.get("ocr_results", 0)),
        "ocr_reviews": int(removed_counts.get("ocr_reviews", 0)),
        "ocr_structures": int(removed_counts.get("ocr_structures", 0)),
        "ocr_status": int(removed_counts.get("ocr_status", 0)),
        "temporary": int(removed_counts.get("temporary", 0)),
    }

    # Recreate empty work folders; learning stays untouched.
    for path in (
        StoragePath / "originals",
        StoragePath / "uploads" / "zips",
        StoragePath / "orders" / "originals",
        StoragePath / "orders" / "index",
        StoragePath / "orders" / "worksheets",
        StoragePath / "temporary" / "rendered",
        results / "preprocessed",
        results / "ocr",
        results / "ocr-edits",
        results / "ocr-reviews",
        results / "ocr-structures",
        results / "ocr-status",
        results / "ocr-batches",
        results / "auto-pipelines",
        results / "exports",
        results / "order-matches",
        results / "receiving",
    ):
        path.mkdir(parents=True, exist_ok=True)

    # Safety: never remove learning path.
    if not LearningPath.exists():
        ensure_learning_store()

    try:
        rebuild_content_index(originals_path)
    except Exception as exc:  # noqa: BLE001
        failures.append({"path": str(originals_path / ".content-hashes.json"), "error": str(exc)})

    return {
        "ok": len(failures) == 0,
        "mode": "test_session",
        "vault": vault,
        "purged_document_count": int(vault.get("purged_document_count") or 0),
        "purged_zip_count": int(vault.get("purged_zip_count") or 0),
        "remaining_document_count": int(vault.get("remaining_document_count") or 0),
        "removed": removed,
        "failures": failures,
        "preserved": PRESERVE_NOTES,
        "deleted": list(DELETE_NOTES) + EXTRA_DELETE_NOTES,
        "learning": learning_status(),
    }
