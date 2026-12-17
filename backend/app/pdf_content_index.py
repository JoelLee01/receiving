"""Content-hash index for PDF originals (SHA-256). Local-first, no cloud."""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any


_LOCK = threading.RLock()
_INDEX_NAME = ".content-hashes.json"


class DuplicatePdfError(ValueError):
    """Raised when upload bytes match an already-stored PDF."""

    def __init__(self, *, existing_id: str, existing_filename: str, content_sha256: str):
        self.existing_id = existing_id
        self.existing_filename = existing_filename
        self.content_sha256 = content_sha256
        super().__init__(
            f"이미 등록된 동일 파일입니다 (내용 중복): {existing_filename}"
        )


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _index_path(originals_path: Path) -> Path:
    return originals_path / _INDEX_NAME


def _load_index(originals_path: Path) -> dict[str, str]:
    path = _index_path(originals_path)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        str(key): str(value)
        for key, value in data.items()
        if isinstance(key, str) and isinstance(value, str)
    }


def _save_index(originals_path: Path, index: dict[str, str]) -> None:
    path = _index_path(originals_path)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(index, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    temporary.replace(path)


def _document_id_from_path(path: Path) -> str | None:
    document_id, separator, _filename = path.name.partition("__")
    if not separator or not document_id:
        return None
    return document_id


def rebuild_content_index(originals_path: Path) -> dict[str, str]:
    """Scan stored PDFs and rebuild SHA-256 → document_id map."""
    index: dict[str, str] = {}
    for path in sorted(originals_path.glob("*__*.pdf")):
        document_id = _document_id_from_path(path)
        if not document_id:
            continue
        try:
            digest = sha256_file(path)
        except OSError:
            continue
        # Keep the first (oldest by sorted name) when collisions already exist.
        index.setdefault(digest, document_id)
    _save_index(originals_path, index)
    return index


def ensure_content_index(originals_path: Path) -> dict[str, str]:
    with _LOCK:
        index = _load_index(originals_path)
        pdf_ids = {
            document_id
            for path in originals_path.glob("*__*.pdf")
            if (document_id := _document_id_from_path(path))
        }
        indexed_ids = set(index.values())
        if not index or indexed_ids != pdf_ids:
            return rebuild_content_index(originals_path)
        return index


def find_existing_by_hash(
    originals_path: Path,
    content_sha256: str,
) -> tuple[str, str] | None:
    """Return (document_id, filename) if the hash is already stored."""
    with _LOCK:
        index = ensure_content_index(originals_path)
        document_id = index.get(content_sha256)
        if not document_id:
            return None
        matches = list(originals_path.glob(f"{document_id}__*.pdf"))
        if not matches:
            # Stale index entry — rebuild once and retry.
            index = rebuild_content_index(originals_path)
            document_id = index.get(content_sha256)
            if not document_id:
                return None
            matches = list(originals_path.glob(f"{document_id}__*.pdf"))
            if not matches:
                return None
        filename = matches[0].name.partition("__")[2]
        return document_id, filename


def register_content_hash(
    originals_path: Path,
    *,
    content_sha256: str,
    document_id: str,
) -> None:
    with _LOCK:
        index = ensure_content_index(originals_path)
        index[content_sha256] = document_id
        _save_index(originals_path, index)


def unregister_document(originals_path: Path, document_id: str) -> None:
    with _LOCK:
        index = _load_index(originals_path)
        if not index:
            return
        changed = False
        for digest, mapped_id in list(index.items()):
            if mapped_id == document_id:
                del index[digest]
                changed = True
        if changed:
            _save_index(originals_path, index)


def duplicate_issue_payload(
    *,
    filename: str,
    existing_id: str,
    existing_filename: str,
    content_sha256: str,
) -> dict[str, Any]:
    return {
        "filename": filename,
        "message": f"이미 등록된 동일 파일입니다 (내용 중복): {existing_filename}",
        "existing_id": existing_id,
        "existing_filename": existing_filename,
        "content_sha256": content_sha256,
    }
