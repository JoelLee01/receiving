from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Literal

from .atomic_io import ensure_directory, write_json_atomic
from .ocr import OCRDPI, OCRResultsPath, OCRSource, list_ocr_runs, run_ocr_batch


BackendPath = Path(__file__).resolve().parents[1]
OCRStatusPath = BackendPath / "storage" / "results" / "ocr-status"
OCRBatchJobsPath = BackendPath / "storage" / "results" / "ocr-batches"
for path in (OCRStatusPath, OCRBatchJobsPath):
    ensure_directory(path)

DocumentOcrStatus = Literal["pending", "running", "success", "failed", "skipped"]
SupplierStatus = Literal["uncertain", "confirmed"]


def supplier_candidate_from_filename(filename: str) -> dict[str, str]:
    """Derive supplier from PDF filename for automatic receiving.

    Filename stems like `블랙바나나.pdf` are treated as auto-identified suppliers
    so operators do not confirm every document manually. Conflicts with order
    names are resolved later via supplier_alias.

    Multi-page splits (`깜장콩1.pdf`, `깜장콩2.pdf`) map to the same supplier.
    """
    from .supplier_alias import strip_supplier_scan_suffix

    stem = Path(filename).stem.strip() or filename
    # Drop trailing copy markers: "이레 (1)", "블랙코튼_copy"
    cleaned = stem
    for token in ("_copy", " copy"):
        cleaned = cleaned.replace(token, "")
    cleaned = cleaned.strip() or stem
    cleaned = strip_supplier_scan_suffix(cleaned) or cleaned
    return {
        "supplier_display_name": cleaned,
        "supplier_status": "confirmed",
        "supplier_origin": "filename",
    }


def find_latest_successful_run(
    document_id: str,
    *,
    dpi: OCRDPI,
    source: OCRSource,
) -> dict[str, Any] | None:
    for manifest in list_ocr_runs(document_id):
        if manifest.get("source") != source:
            continue
        for document in manifest.get("documents", []):
            if document.get("document_id") != document_id:
                continue
            for dpi_block in document.get("dpis", []):
                if dpi_block.get("dpi") != dpi:
                    continue
                pages = dpi_block.get("pages") or []
                if not pages:
                    continue
                if any(page.get("error") for page in pages):
                    continue
                item_count = sum(int(page.get("item_count") or 0) for page in pages)
                return {
                    "run_id": manifest.get("run_id"),
                    "item_count": item_count,
                    "page_count": document.get("page_count"),
                    "created_at": manifest.get("created_at"),
                }
    return None


def get_document_status(document_id: str) -> dict[str, Any] | None:
    path = OCRStatusPath / f"{document_id}.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def list_document_statuses() -> list[dict[str, Any]]:
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(OCRStatusPath.glob("*.json"))
    ]


def save_document_status(record: dict[str, Any]) -> dict[str, Any]:
    document_id = record["document_id"]
    path = OCRStatusPath / f"{document_id}.json"
    write_json_atomic(path, record)
    return record


def sync_document_status_from_existing(
    *,
    document_id: str,
    filename: str,
    dpi: OCRDPI = 200,
    source: OCRSource = "rendered",
) -> dict[str, Any]:
    existing = get_document_status(document_id)
    success = find_latest_successful_run(document_id, dpi=dpi, source=source)
    supplier = supplier_candidate_from_filename(filename)
    if success is not None:
        record = {
            "document_id": document_id,
            "filename": filename,
            **supplier,
            "status": "success",
            "dpi": dpi,
            "source": source,
            "last_run_id": success["run_id"],
            "item_count": success["item_count"],
            "page_count": success.get("page_count"),
            "error": None,
            "updated_at": success.get("created_at")
            or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        return save_document_status(record)
    if existing is not None:
        existing.update({"filename": filename, **supplier})
        return save_document_status(existing)
    return save_document_status(
        {
            "document_id": document_id,
            "filename": filename,
            **supplier,
            "status": "pending",
            "dpi": dpi,
            "source": source,
            "last_run_id": None,
            "item_count": None,
            "page_count": None,
            "error": None,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
    )


def run_documents_ocr(
    *,
    documents: list[tuple[str, str, Path]],
    dpi: OCRDPI = 200,
    source: OCRSource = "rendered",
    force: bool = False,
    only_failed: bool = False,
) -> dict[str, Any]:
    """Run OCR per document, skipping successful ones unless forced.

    Existing OCR run folders/manifests are never rewritten. Each execution uses a
    new run_id. Failures do not stop the remaining documents.
    """
    batch_id = str(uuid.uuid4())
    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    wall_started = time.perf_counter()
    results: list[dict[str, Any]] = []
    success_count = 0
    failed_count = 0
    skipped_count = 0
    pending: list[tuple[str, str, Path, dict[str, Any]]] = []

    for document_id, filename, pdf_path in documents:
        supplier = supplier_candidate_from_filename(filename)
        current = sync_document_status_from_existing(
            document_id=document_id,
            filename=filename,
            dpi=dpi,
            source=source,
        )

        if only_failed and current.get("status") != "failed":
            skipped_count += 1
            results.append(
                {
                    **current,
                    "status": "skipped",
                    "skip_reason": "only_failed_filter",
                }
            )
            continue

        if (
            not force
            and not only_failed
            and current.get("status") == "success"
            and current.get("last_run_id")
        ):
            skipped_count += 1
            results.append(
                {
                    **current,
                    "status": "skipped",
                    "skip_reason": "already_success",
                }
            )
            continue

        running = {
            **current,
            **supplier,
            "status": "running",
            "dpi": dpi,
            "source": source,
            "error": None,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        save_document_status(running)
        pending.append((document_id, filename, pdf_path, current))

    ocr_timing: dict[str, Any] | None = None
    if pending:
        run_id = str(uuid.uuid4())
        try:
            summary = run_ocr_batch(
                run_id=run_id,
                documents=[(document_id, filename, pdf_path) for document_id, filename, pdf_path, _ in pending],
                dpis=[dpi],
                source=source,
            )
            ocr_timing = summary.get("timing")
            by_id = {
                item.get("document_id"): item
                for item in summary.get("documents", [])
            }
        except Exception as exc:
            # Whole-batch failure: mark all pending failed, keep prior last_run_id.
            for document_id, filename, _pdf_path, current in pending:
                supplier = supplier_candidate_from_filename(filename)
                record = {
                    "document_id": document_id,
                    "filename": filename,
                    **supplier,
                    "status": "failed",
                    "dpi": dpi,
                    "source": source,
                    "last_run_id": current.get("last_run_id"),
                    "item_count": current.get("item_count"),
                    "page_count": current.get("page_count"),
                    "error": str(exc),
                    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
                save_document_status(record)
                failed_count += 1
                results.append(record)
            by_id = {}
            summary = None

        if summary is not None:
            for document_id, filename, _pdf_path, current in pending:
                supplier = supplier_candidate_from_filename(filename)
                document_summary = by_id.get(document_id)
                try:
                    if document_summary is None:
                        raise RuntimeError("OCR 배치 결과에 문서가 없습니다.")
                    page_errors = [
                        page.get("error")
                        for dpi_block in document_summary.get("dpis", [])
                        for page in dpi_block.get("pages", [])
                        if page.get("error")
                    ]
                    if page_errors:
                        raise RuntimeError(page_errors[0])
                    item_count = sum(
                        int(page.get("item_count") or 0)
                        for dpi_block in document_summary.get("dpis", [])
                        for page in dpi_block.get("pages", [])
                    )
                    record = {
                        "document_id": document_id,
                        "filename": filename,
                        **supplier,
                        "status": "success",
                        "dpi": dpi,
                        "source": source,
                        "last_run_id": run_id,
                        "item_count": item_count,
                        "page_count": document_summary.get("page_count"),
                        "error": None,
                        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    }
                    save_document_status(record)
                    success_count += 1
                    results.append(record)
                except Exception as exc:
                    record = {
                        "document_id": document_id,
                        "filename": filename,
                        **supplier,
                        "status": "failed",
                        "dpi": dpi,
                        "source": source,
                        "last_run_id": current.get("last_run_id"),
                        "item_count": current.get("item_count"),
                        "page_count": current.get("page_count"),
                        "error": str(exc),
                        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    }
                    save_document_status(record)
                    failed_count += 1
                    results.append(record)

    wall_ms = round((time.perf_counter() - wall_started) * 1000, 2)
    batch = {
        "batch_id": batch_id,
        "created_at": started_at,
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "dpi": dpi,
        "source": source,
        "force": force,
        "only_failed": only_failed,
        "summary": {
            "total": len(documents),
            "success": success_count,
            "failed": failed_count,
            "skipped": skipped_count,
            "wall_ms": wall_ms,
            "avg_ms_per_processed": (
                round(wall_ms / max(success_count + failed_count, 1), 2)
                if (success_count + failed_count)
                else None
            ),
            "timing": ocr_timing,
        },
        "documents": results,
        # Explicit note for callers: supplier names are filename candidates only.
        "supplier_note": "supplier_display_name is a filename candidate and remains uncertain until reviewed",
    }
    batch_path = OCRBatchJobsPath / f"{batch_id}.json"
    write_json_atomic(batch_path, batch)
    return batch


def protected_ocr_json_paths() -> list[Path]:
    if not OCRResultsPath.exists():
        return []
    return sorted(path for path in OCRResultsPath.rglob("*.json"))
