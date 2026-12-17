"""Scoped janggi (vault) purge: document-linked artifacts only.

Preserves orders, supplier aliases, product-field-memory, pipelines, exports,
receiving/match history, and app settings/models.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from .ocr import delete_ocr_results_for_document
from .ocr_batch import OCRStatusPath
from .ocr_review import OCRReviewsPath
from .ocr_structure import OCRStructuresPath
from .pdf_content_index import rebuild_content_index, unregister_document


PRESERVE_NOTES = [
    "발주 원본 엑셀 (storage/orders)",
    "거래처 alias / supplier 설정",
    "product-field-memory",
    "처리 이력 (auto-pipelines)",
    "완료·입고 export 파일",
    "order-matches / receiving 이력 JSON",
    "프로그램 설정·OCR 모델",
]

DELETE_NOTES = [
    "장끼 PDF 원본",
    "ZIP 업로드 원본",
    "OCR JSON / manifest (해당 document_id)",
    "OCR 구조화 결과 (해당 document_id)",
    "장끼별 검수·수정 sidecar",
    "장끼 처리 상태 (ocr-status)",
    "렌더·전처리 임시 파일",
    "SHA-256 중복 인덱스 항목",
]


def list_original_documents(originals_path: Path) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for path in sorted(originals_path.glob("*__*.pdf")):
        document_id, separator, filename = path.name.partition("__")
        if not separator or not document_id:
            continue
        items.append({"document_id": document_id, "filename": filename, "path": str(path)})
    return items


def _unlink(path: Path, failures: list[dict[str, str]]) -> bool:
    try:
        if path.is_file() or path.is_symlink():
            path.unlink(missing_ok=True)
            return True
        return False
    except OSError as exc:
        failures.append({"path": str(path), "error": str(exc)})
        return False


def _rmtree(path: Path, failures: list[dict[str, str]]) -> bool:
    if not path.exists():
        return False
    try:
        shutil.rmtree(path)
        return True
    except OSError as exc:
        failures.append({"path": str(path), "error": str(exc)})
        return False


def _purge_structures_for_document(document_id: str, failures: list[dict[str, str]]) -> int:
    removed = 0
    if not OCRStructuresPath.exists():
        return 0
    for index_path in list(OCRStructuresPath.glob("*.json")):
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            continue
        if str(index.get("document_id") or "") != document_id:
            continue
        structure_id = str(index.get("structure_id") or index_path.stem)
        if _unlink(index_path, failures):
            removed += 1
        if structure_id:
            _rmtree(OCRStructuresPath / structure_id, failures)
    # Residual folders keyed by document_id under any structure run.
    for path in list(OCRStructuresPath.rglob(document_id)):
        if path.is_dir() and path.name == document_id:
            _rmtree(path, failures)
    return removed


def purge_document_artifacts(
    *,
    document_id: str,
    originals_path: Path,
    rendered_path: Path,
    preprocessed_path: Path,
    failures: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Remove one document's vault artifacts. Does not touch shared learning/history."""
    failures = failures if failures is not None else []
    removed: dict[str, Any] = {
        "document_id": document_id,
        "original": False,
        "ocr_status": False,
        "review": False,
        "structures": 0,
        "rendered": False,
        "preprocessed": False,
    }

    matches = list(originals_path.glob(f"{document_id}__*.pdf"))
    for path in matches:
        if _unlink(path, failures):
            removed["original"] = True
    unregister_document(originals_path, document_id)

    try:
        delete_ocr_results_for_document(document_id)
    except Exception as exc:  # noqa: BLE001 - report partial failure
        failures.append({"path": f"ocr/{document_id}", "error": str(exc)})

    status_path = OCRStatusPath / f"{document_id}.json"
    if _unlink(status_path, failures):
        removed["ocr_status"] = True

    review_path = OCRReviewsPath / f"{document_id}.json"
    if _unlink(review_path, failures):
        removed["review"] = True

    removed["structures"] = _purge_structures_for_document(document_id, failures)
    if _rmtree(rendered_path / document_id, failures):
        removed["rendered"] = True
    if _rmtree(preprocessed_path / document_id, failures):
        removed["preprocessed"] = True

    return removed


def preview_vault_purge(
    *,
    originals_path: Path,
    zip_uploads_path: Path,
) -> dict[str, Any]:
    documents = list_original_documents(originals_path)
    zips = sorted(zip_uploads_path.glob("*__*.zip")) if zip_uploads_path.exists() else []
    return {
        "document_count": len(documents),
        "zip_count": len(zips),
        "documents": [
            {"document_id": item["document_id"], "filename": item["filename"]}
            for item in documents
        ],
        "zips": [path.name for path in zips],
        "will_delete": DELETE_NOTES,
        "will_preserve": PRESERVE_NOTES,
    }


def purge_all_vault(
    *,
    originals_path: Path,
    zip_uploads_path: Path,
    rendered_path: Path,
    preprocessed_path: Path,
) -> dict[str, Any]:
    preview = preview_vault_purge(
        originals_path=originals_path,
        zip_uploads_path=zip_uploads_path,
    )
    failures: list[dict[str, str]] = []
    purged_documents: list[dict[str, Any]] = []

    for item in preview["documents"]:
        purged_documents.append(
            purge_document_artifacts(
                document_id=item["document_id"],
                originals_path=originals_path,
                rendered_path=rendered_path,
                preprocessed_path=preprocessed_path,
                failures=failures,
            )
        )

    zips_removed = 0
    if zip_uploads_path.exists():
        for path in list(zip_uploads_path.glob("*__*.zip")):
            if _unlink(path, failures):
                zips_removed += 1
        # Also clear any leftover non-matching zip payloads in the zip folder.
        for path in list(zip_uploads_path.glob("*.zip")):
            if path.is_file() and _unlink(path, failures):
                zips_removed += 1

    # Rebuild hash index from remaining originals (should be empty).
    try:
        rebuild_content_index(originals_path)
    except Exception as exc:  # noqa: BLE001
        failures.append({"path": str(originals_path / ".content-hashes.json"), "error": str(exc)})

    remaining = list_original_documents(originals_path)
    return {
        "ok": len(failures) == 0 and len(remaining) == 0,
        "purged_document_count": len(purged_documents),
        "purged_zip_count": zips_removed,
        "remaining_document_count": len(remaining),
        "failures": failures,
        "documents": purged_documents,
        "preserved": PRESERVE_NOTES,
        "deleted": DELETE_NOTES,
    }


def verify_preserved_paths(backend_path: Path) -> dict[str, bool]:
    storage = backend_path / "storage"
    learning = storage / "learning"
    return {
        "learning": learning.exists(),
        "supplier_aliases": (learning / "supplier-aliases").exists()
        or (storage / "results" / "supplier-aliases").exists(),
        "product_field_memory": (learning / "product-field-memory").exists()
        or (storage / "results" / "product-field-memory").exists(),
        "orders_folder": (storage / "orders").exists(),
        "auto_pipelines": (storage / "results" / "auto-pipelines").exists(),
        "exports": (storage / "results" / "exports").exists(),
        "order_matches": (storage / "results" / "order-matches").exists(),
        "receiving": (storage / "results" / "receiving").exists(),
    }
