"""Non-destructive work-session marker (does not touch OCR/PDF/pipeline files)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


BackendPath = Path(__file__).resolve().parents[1]
SessionPath = BackendPath / "storage" / "session"
SessionStateFile = SessionPath / "work-session.json"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def ensure_session_store() -> None:
    SessionPath.mkdir(parents=True, exist_ok=True)


def load_session_state() -> dict[str, Any]:
    ensure_session_store()
    if not SessionStateFile.is_file():
        return {
            "active": True,
            "updated_at": None,
            "ended_at": None,
            "note": "default_active_when_work_files_exist",
        }
    try:
        data = json.loads(SessionStateFile.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {
            "active": True,
            "updated_at": None,
            "ended_at": None,
            "note": "corrupt_state_treated_as_active",
        }
    if not isinstance(data, dict):
        return {
            "active": True,
            "updated_at": None,
            "ended_at": None,
            "note": "invalid_state_treated_as_active",
        }
    return data


def mark_session_ended(*, reason: str = "api_session_end") -> dict[str, Any]:
    """Flip session marker to inactive. Never deletes storage artifacts."""
    ensure_session_store()
    payload = {
        "active": False,
        "ended_at": _now(),
        "updated_at": _now(),
        "reason": reason,
        "destructive": False,
        "note": "session/end only updates this marker; PDFs/OCR/pipelines/reviews/orders/learning are kept",
    }
    temporary = SessionStateFile.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(SessionStateFile)
    return payload


def mark_session_active(*, reason: str = "work_detected") -> dict[str, Any]:
    ensure_session_store()
    payload = {
        "active": True,
        "ended_at": None,
        "updated_at": _now(),
        "reason": reason,
        "destructive": False,
    }
    temporary = SessionStateFile.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(SessionStateFile)
    return payload
