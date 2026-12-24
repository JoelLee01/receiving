"""Local OCR Agent pairing, bind mode, and request security helpers.

Token/pairing-code plaintext is never written to logs or pairing.json —
only SHA-256 hashes are persisted under storage/agent/.
Plaintext bearer for Vercel restore is kept in Windows Credential Manager
(target DongdaemunReceiving/AgentBearer), never logged.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import sys
import time
from pathlib import Path
from typing import Any

BackendPath = Path(__file__).resolve().parents[1]
StoragePath = BackendPath / "storage"
AgentPath = StoragePath / "agent"
PairingStatePath = AgentPath / "pairing.json"

APP_VERSION = "0.2.10"

# Windows Credential Manager target (Generic). Plaintext never lands in pairing.json.
CRED_TARGET_NAME = "DongdaemunReceiving/AgentBearer"

_logger = logging.getLogger("saip.agent_security")

# In-process fallback used when WinCred is unavailable (non-Windows / tests).
# Cleared on revoke; never written to disk.
_memory_token_store: dict[str, str] = {}

# Production Vercel origin only — no *.vercel.app wildcards.
OPERATIONS_ORIGIN = "https://ocr-receiving.vercel.app"

LOCAL_UI_ORIGINS = frozenset(
    {
        "http://127.0.0.1:3000",
        "http://localhost:3000",
        "http://127.0.0.1:4000",
        "http://localhost:4000",
        # Local Agent pairing HTML page served by the API itself.
        "http://127.0.0.1:18000",
        "http://localhost:18000",
    }
)

ALLOWED_LOOPBACK_HOSTS = frozenset(
    {
        "127.0.0.1:18000",
        "localhost:18000",
        "127.0.0.1",
        "localhost",
    }
)

PAIRING_CODE_TTL_SEC = 5 * 60
PAIRING_CODE_BYTES = 5  # ~8 chars base32-ish via token_urlsafe
PAIRING_MAX_FAILURES = 5
PAIRING_LOCKOUT_SEC = 60
TOKEN_BYTES = 32


def bind_mode() -> str:
    raw = (os.getenv("SAIP_BIND_MODE") or "local").strip().lower()
    return "lan" if raw == "lan" else "local"


def bind_host() -> str:
    return "0.0.0.0" if bind_mode() == "lan" else "127.0.0.1"


def ensure_agent_store() -> None:
    AgentPath.mkdir(parents=True, exist_ok=True)
    if not PairingStatePath.is_file():
        _atomic_write_state(_empty_state())


def _empty_state() -> dict[str, Any]:
    return {
        "token_hash": None,
        "token_created_at": None,
        "pairing_code_hash": None,
        "pairing_expires_at": None,
        "pairing_used": False,
        "fail_count": 0,
        "lock_until": None,
    }


def _read_state() -> dict[str, Any]:
    ensure_agent_store()
    try:
        data = json.loads(PairingStatePath.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return _empty_state()
        merged = _empty_state()
        merged.update({k: data.get(k) for k in merged.keys()})
        return merged
    except (OSError, json.JSONDecodeError):
        return _empty_state()


def _atomic_write_state(state: dict[str, Any]) -> None:
    AgentPath.mkdir(parents=True, exist_ok=True)
    tmp = PairingStatePath.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(PairingStatePath)


def _write_state(state: dict[str, Any]) -> None:
    _atomic_write_state(state)


def _hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _now() -> float:
    return time.time()


def _is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    return host.strip().lower() in ALLOWED_LOOPBACK_HOSTS


def _cred_write(token: str) -> bool:
    """Store plaintext bearer in Windows Credential Manager (user scope)."""
    if not token:
        return False
    if sys.platform != "win32":
        _memory_token_store[CRED_TARGET_NAME] = token
        return True
    try:
        import ctypes
        from ctypes import wintypes

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
                ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        CRED_TYPE_GENERIC = 1
        CRED_PERSIST_LOCAL_MACHINE = 2
        blob = token.encode("utf-16-le")
        blob_buf = ctypes.create_string_buffer(blob)
        cred = CREDENTIAL()
        cred.Flags = 0
        cred.Type = CRED_TYPE_GENERIC
        cred.TargetName = CRED_TARGET_NAME
        cred.Comment = None
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(blob_buf, ctypes.POINTER(ctypes.c_char))
        cred.Persist = CRED_PERSIST_LOCAL_MACHINE
        cred.AttributeCount = 0
        cred.Attributes = None
        cred.TargetAlias = None
        cred.UserName = ""
        advapi = ctypes.windll.advapi32
        if not advapi.CredWriteW(ctypes.byref(cred), 0):
            _memory_token_store[CRED_TARGET_NAME] = token
            return True
        return True
    except Exception:  # noqa: BLE001
        _logger.warning("CredWrite unavailable; using memory token store")
        _memory_token_store[CRED_TARGET_NAME] = token
        return True


def _cred_read() -> str | None:
    if sys.platform != "win32":
        return _memory_token_store.get(CRED_TARGET_NAME)
    try:
        import ctypes
        from ctypes import wintypes

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
                ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        CRED_TYPE_GENERIC = 1
        advapi = ctypes.windll.advapi32
        ptr = ctypes.POINTER(CREDENTIAL)()
        if not advapi.CredReadW(CRED_TARGET_NAME, CRED_TYPE_GENERIC, 0, ctypes.byref(ptr)):
            return _memory_token_store.get(CRED_TARGET_NAME)
        try:
            cred = ptr.contents
            size = int(cred.CredentialBlobSize)
            if size <= 0 or not cred.CredentialBlob:
                return None
            raw = ctypes.string_at(cred.CredentialBlob, size)
            return raw.decode("utf-16-le")
        finally:
            advapi.CredFree(ptr)
    except Exception:  # noqa: BLE001
        return _memory_token_store.get(CRED_TARGET_NAME)


def _cred_delete() -> None:
    _memory_token_store.pop(CRED_TARGET_NAME, None)
    if sys.platform != "win32":
        return
    try:
        import ctypes

        CRED_TYPE_GENERIC = 1
        ctypes.windll.advapi32.CredDeleteW(CRED_TARGET_NAME, CRED_TYPE_GENERIC, 0)
    except Exception:  # noqa: BLE001
        pass


def is_locked(state: dict[str, Any] | None = None) -> bool:
    st = state or _read_state()
    lock_until = st.get("lock_until")
    if lock_until is None:
        return False
    try:
        return float(lock_until) > _now()
    except (TypeError, ValueError):
        return False


def lock_remaining_sec(state: dict[str, Any] | None = None) -> int:
    st = state or _read_state()
    lock_until = st.get("lock_until")
    if lock_until is None:
        return 0
    try:
        return max(0, int(float(lock_until) - _now()))
    except (TypeError, ValueError):
        return 0


def _register_failure(state: dict[str, Any]) -> dict[str, Any]:
    fails = int(state.get("fail_count") or 0) + 1
    state["fail_count"] = fails
    if fails >= PAIRING_MAX_FAILURES:
        state["lock_until"] = _now() + PAIRING_LOCKOUT_SEC
        state["fail_count"] = 0
    _write_state(state)
    return state


def _clear_failures(state: dict[str, Any]) -> None:
    state["fail_count"] = 0
    state["lock_until"] = None
    _write_state(state)


def start_pairing() -> dict[str, Any]:
    """Create a one-time pairing code. Returns plaintext code once (never logged)."""
    state = _read_state()
    if is_locked(state):
        return {
            "ok": False,
            "error": "rate_limited",
            "retry_after_sec": lock_remaining_sec(state),
        }
    code = secrets.token_urlsafe(PAIRING_CODE_BYTES).replace("-", "").replace("_", "")[:8].upper()
    state["pairing_code_hash"] = _hash_secret(code)
    state["pairing_expires_at"] = _now() + PAIRING_CODE_TTL_SEC
    state["pairing_used"] = False
    _write_state(state)
    return {
        "ok": True,
        "code": code,
        "expires_in_sec": PAIRING_CODE_TTL_SEC,
        "operations_origin": OPERATIONS_ORIGIN,
    }


def confirm_pairing(code: str) -> dict[str, Any]:
    """Exchange a one-time code for a long-lived bearer token (plaintext returned once)."""
    state = _read_state()
    if is_locked(state):
        return {
            "ok": False,
            "error": "rate_limited",
            "retry_after_sec": lock_remaining_sec(state),
        }
    raw = (code or "").strip().upper()
    if not raw or not state.get("pairing_code_hash"):
        _register_failure(state)
        return {"ok": False, "error": "invalid_code"}
    if state.get("pairing_used"):
        _register_failure(state)
        return {"ok": False, "error": "code_already_used"}
    expires = state.get("pairing_expires_at")
    try:
        if expires is None or float(expires) < _now():
            _register_failure(state)
            return {"ok": False, "error": "code_expired"}
    except (TypeError, ValueError):
        _register_failure(state)
        return {"ok": False, "error": "code_expired"}

    if not hmac.compare_digest(state["pairing_code_hash"], _hash_secret(raw)):
        _register_failure(state)
        return {"ok": False, "error": "invalid_code"}

    token = secrets.token_urlsafe(TOKEN_BYTES)
    state["token_hash"] = _hash_secret(token)
    state["token_created_at"] = _now()
    state["pairing_code_hash"] = None
    state["pairing_expires_at"] = None
    state["pairing_used"] = True
    _clear_failures(state)
    _cred_write(token)
    return {
        "ok": True,
        "token": token,
        "operations_origin": OPERATIONS_ORIGIN,
        "agent_version": APP_VERSION,
    }


def revoke_pairing() -> dict[str, Any]:
    state = _read_state()
    state["token_hash"] = None
    state["token_created_at"] = None
    state["pairing_code_hash"] = None
    state["pairing_expires_at"] = None
    state["pairing_used"] = False
    _write_state(state)
    _cred_delete()
    return {"ok": True, "paired": False}


def restore_session(*, origin: str | None, host: str | None) -> dict[str, Any]:
    """Rehydrate bearer for Vercel from Credential Manager (loopback + operations Origin only)."""
    state = _read_state()
    if is_locked(state):
        return {
            "ok": False,
            "error": "rate_limited",
            "retry_after_sec": lock_remaining_sec(state),
        }
    if classify_origin(origin) != "operations":
        return {"ok": False, "error": "forbidden"}
    if not _is_loopback_host(host):
        return {"ok": False, "error": "forbidden"}
    if not has_paired_token():
        _register_failure(state)
        return {"ok": False, "error": "pairing_required"}
    token = _cred_read()
    if not token or not verify_bearer_token(f"Bearer {token}"):
        _register_failure(state)
        return {"ok": False, "error": "token_revoked"}
    _clear_failures(state)
    return {
        "ok": True,
        "token": token,
        "operations_origin": OPERATIONS_ORIGIN,
        "agent_version": APP_VERSION,
    }

def has_paired_token() -> bool:
    return bool(_read_state().get("token_hash"))


def verify_bearer_token(authorization: str | None) -> bool:
    if not authorization:
        return False
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return False
    token = parts[1].strip()
    if not token:
        return False
    stored = _read_state().get("token_hash")
    if not stored:
        return False
    return hmac.compare_digest(str(stored), _hash_secret(token))


def is_lan_origin(origin: str) -> bool:
    if not origin:
        return False
    # http://192.168.x.x:3000 etc.
    import re

    return bool(
        re.match(
            r"^https?://("
            r"(?:192\.168|10)\.\d{1,3}\.\d{1,3}|"
            r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
            r")(?::\d+)?$",
            origin,
        )
    )


def classify_origin(origin: str | None) -> str:
    """Return: operations | local_ui | lan_ui | missing | other."""
    if not origin:
        return "missing"
    if origin == OPERATIONS_ORIGIN:
        return "operations"
    if origin in LOCAL_UI_ORIGINS:
        return "local_ui"
    if bind_mode() == "lan" and is_lan_origin(origin):
        return "lan_ui"
    return "other"


def host_allowed(host: str | None) -> bool:
    if not host:
        return False
    h = host.strip().lower()
    if h in ALLOWED_LOOPBACK_HOSTS:
        return True
    if bind_mode() == "lan":
        # Allow machine LAN IP:port when explicitly in lan mode.
        import re

        return bool(
            re.match(
                r"^("
                r"(?:192\.168|10)\.\d{1,3}\.\d{1,3}|"
                r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
                r")(?::\d+)?$",
                h,
            )
        )
    return False


def cors_allow_origins() -> list[str]:
    origins = [OPERATIONS_ORIGIN, *sorted(LOCAL_UI_ORIGINS)]
    return origins


def cors_allow_origin_regex() -> str | None:
    if bind_mode() != "lan":
        return None
    return (
        r"https?://("
        r"(?:192\.168|10)\.\d{1,3}\.\d{1,3}|"
        r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
        r")(?::\d+)?"
    )


def public_paths() -> frozenset[str]:
    """Paths that skip bearer auth (still subject to Host checks)."""
    return frozenset(
        {
            "/health",
            "/api/agent/status",
            "/api/agent/pairing/confirm",
            "/api/agent/session/restore",
            "/agent/pair",
            "/docs",
            "/openapi.json",
            "/redoc",
        }
    )


def pairing_start_allowed_origin(origin_class: str) -> bool:
    # Pairing code generation only from local agent UI / loopback tools — not from Vercel.
    return origin_class in {"local_ui", "missing"}


def agent_status_payload(*, ocr_ready: bool | None = None, ocr_device: str | None = None) -> dict[str, Any]:
    state = _read_state()
    storage = StoragePath
    free_bytes = None
    try:
        usage = os.statvfs(storage) if hasattr(os, "statvfs") else None
        if usage:
            free_bytes = usage.f_bavail * usage.f_frsize
    except OSError:
        free_bytes = None
    if free_bytes is None:
        try:
            import shutil

            free_bytes = shutil.disk_usage(str(storage)).free
        except OSError:
            free_bytes = None

    pairing_active = bool(
        state.get("pairing_code_hash")
        and not state.get("pairing_used")
        and state.get("pairing_expires_at")
        and float(state["pairing_expires_at"]) > _now()
    )
    return {
        "ok": True,
        "agent": True,
        "version": APP_VERSION,
        "bind_mode": bind_mode(),
        "bind_host": bind_host(),
        "operations_origin": OPERATIONS_ORIGIN,
        "paired": has_paired_token(),
        "pairing_code_active": pairing_active,
        "ocr_ready": ocr_ready,
        "ocr_device": ocr_device,
        "storage_path": str(storage.resolve()),
        "disk_free_bytes": free_bytes,
        "rate_limited": is_locked(state),
        "retry_after_sec": lock_remaining_sec(state) if is_locked(state) else 0,
    }
