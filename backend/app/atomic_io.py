"""Windows-safe atomic file replace helpers."""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any


def _unique_backup_path(path: Path) -> Path:
    """Allocate a backup path that does not overwrite an existing file."""
    for _ in range(64):
        candidate = path.with_name(f"{path.name}.filebak-{uuid.uuid4().hex[:8]}")
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"Could not allocate a unique backup name for {path}")


def _assert_parents_are_directories(path: Path) -> None:
    """Refuse to mutate a parent that exists as a non-directory."""
    for parent in path.parents:
        if not parent.exists():
            continue
        if parent.is_dir():
            continue
        raise NotADirectoryError(
            f"Cannot create directory {path}: parent exists and is not a directory: {parent}"
        )


def ensure_directory(path: Path) -> Path:
    """Ensure ``path`` is a directory without destroying storage data.

    - Directory → no-op.
    - Missing → create (parents must not be files).
    - Empty file (0 bytes) → rename aside to a unique ``*.filebak-*`` name, then mkdir.
    - Non-empty file → raise; do not rename or delete.
    - Backup name collision → never overwrite; allocate another unique name.
    - Parent path is a file → raise; do not auto-repair parents.
    """
    path = Path(path)
    if path.is_dir():
        return path

    _assert_parents_are_directories(path)

    if path.is_file():
        size = path.stat().st_size
        if size > 0:
            raise FileExistsError(
                f"Refusing to replace non-empty file with a directory: {path} ({size} bytes)"
            )
        backup = _unique_backup_path(path)
        # Exclusive create-then-replace would still race; exists() check above is enough
        # for install-time 0-byte placeholders. Never overwrite an existing backup.
        if backup.exists():
            raise FileExistsError(f"Backup path already exists: {backup}")
        path.replace(backup)
    elif path.exists():
        raise FileExistsError(
            f"Refusing to replace existing non-directory path with a directory: {path}"
        )

    path.mkdir(parents=True, exist_ok=True)
    return path


def replace_path(source: Path, destination: Path, *, attempts: int = 8) -> None:
    """Replace destination with source, retrying Windows lock/access errors."""
    ensure_directory(destination.parent)
    last_error: Exception | None = None
    for attempt in range(max(1, attempts)):
        try:
            os.replace(source, destination)
            return
        except PermissionError as exc:
            last_error = exc
        except OSError as exc:
            # WinError 5 (access denied) / 32 (sharing violation)
            winerror = getattr(exc, "winerror", None)
            if winerror not in {5, 32} and exc.errno not in {13, 11}:
                raise
            last_error = exc
        time.sleep(0.05 * (attempt + 1))

    # Last resort: copy bytes then remove temp (still best-effort on locked dest).
    try:
        destination.write_bytes(source.read_bytes())
        source.unlink(missing_ok=True)
        return
    except Exception as exc:  # noqa: BLE001
        if last_error is not None:
            raise last_error from exc
        raise


def write_json_atomic(path: Path, payload: Any, *, attempts: int = 8) -> None:
    """Write JSON via a unique temp file, then replace (Windows-safe)."""
    ensure_directory(path.parent)
    temporary = path.with_name(f".{path.stem}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    try:
        replace_path(temporary, path, attempts=attempts)
    finally:
        temporary.unlink(missing_ok=True)
