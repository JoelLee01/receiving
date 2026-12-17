"""Windows-safe atomic file replace helpers."""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any


def replace_path(source: Path, destination: Path, *, attempts: int = 8) -> None:
    """Replace destination with source, retrying Windows lock/access errors."""
    destination.parent.mkdir(parents=True, exist_ok=True)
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
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.stem}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    try:
        replace_path(temporary, path, attempts=attempts)
    finally:
        temporary.unlink(missing_ok=True)
