"""Pairing / bind-mode security unit tests (no OCR)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import agent_security as sec


class AgentSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        root = Path(self._tmpdir.name)
        self.agent_path = root / "agent"
        self.pairing_path = self.agent_path / "pairing.json"
        self.patches = [
            mock.patch.object(sec, "AgentPath", self.agent_path),
            mock.patch.object(sec, "PairingStatePath", self.pairing_path),
            mock.patch.object(sec, "StoragePath", root),
        ]
        for p in self.patches:
            p.start()
        sec.ensure_agent_store()

    def tearDown(self) -> None:
        for p in self.patches:
            p.stop()
        self._tmpdir.cleanup()

    def test_bind_mode_defaults_local(self) -> None:
        with mock.patch.dict("os.environ", {}, clear=False):
            # Ensure unset
            import os

            os.environ.pop("SAIP_BIND_MODE", None)
            self.assertEqual(sec.bind_mode(), "local")
            self.assertEqual(sec.bind_host(), "127.0.0.1")

    def test_pairing_roundtrip_hashes_only(self) -> None:
        started = sec.start_pairing()
        self.assertTrue(started["ok"])
        code = started["code"]
        raw = self.pairing_path.read_text(encoding="utf-8")
        self.assertNotIn(code, raw)
        confirmed = sec.confirm_pairing(code)
        self.assertTrue(confirmed["ok"])
        token = confirmed["token"]
        raw2 = self.pairing_path.read_text(encoding="utf-8")
        self.assertNotIn(token, raw2)
        self.assertTrue(sec.verify_bearer_token(f"Bearer {token}"))
        # one-time code
        again = sec.confirm_pairing(code)
        self.assertFalse(again["ok"])

    def test_confirm_restore_revoke_cred_store(self) -> None:
        store: dict[str, str] = {}
        with (
            mock.patch.object(sec, "_cred_write", side_effect=lambda t: store.__setitem__(sec.CRED_TARGET_NAME, t) or True),
            mock.patch.object(sec, "_cred_read", side_effect=lambda: store.get(sec.CRED_TARGET_NAME)),
            mock.patch.object(sec, "_cred_delete", side_effect=lambda: store.pop(sec.CRED_TARGET_NAME, None)),
        ):
            started = sec.start_pairing()
            confirmed = sec.confirm_pairing(started["code"])
            self.assertTrue(confirmed["ok"])
            token = confirmed["token"]
            self.assertEqual(store.get(sec.CRED_TARGET_NAME), token)

            restored = sec.restore_session(
                origin=sec.OPERATIONS_ORIGIN,
                host="127.0.0.1:18000",
            )
            self.assertTrue(restored["ok"])
            self.assertEqual(restored["token"], token)

            forbidden = sec.restore_session(origin="https://evil.example", host="127.0.0.1:18000")
            self.assertEqual(forbidden.get("error"), "forbidden")

            lan_host = sec.restore_session(origin=sec.OPERATIONS_ORIGIN, host="192.168.0.10:18000")
            self.assertEqual(lan_host.get("error"), "forbidden")

            sec.revoke_pairing()
            self.assertNotIn(sec.CRED_TARGET_NAME, store)
            after = sec.restore_session(origin=sec.OPERATIONS_ORIGIN, host="127.0.0.1:18000")
            self.assertFalse(after["ok"])

    def test_expired_and_rate_limit(self) -> None:
        started = sec.start_pairing()
        code = started["code"]
        state = sec._read_state()
        state["pairing_expires_at"] = 1
        sec._write_state(state)
        bad = sec.confirm_pairing(code)
        self.assertEqual(bad.get("error"), "code_expired")
        for _ in range(sec.PAIRING_MAX_FAILURES):
            sec.confirm_pairing("ZZZZZZZZ")
        locked = sec.confirm_pairing("ZZZZZZZZ")
        self.assertEqual(locked.get("error"), "rate_limited")

    def test_host_allowlist_local(self) -> None:
        with mock.patch.dict("os.environ", {"SAIP_BIND_MODE": "local"}):
            self.assertTrue(sec.host_allowed("127.0.0.1:18000"))
            self.assertFalse(sec.host_allowed("192.168.0.192:18000"))
            self.assertFalse(sec.host_allowed("evil.example:18000"))

    def test_origin_operations_only(self) -> None:
        self.assertEqual(sec.classify_origin(sec.OPERATIONS_ORIGIN), "operations")
        self.assertEqual(sec.classify_origin("https://preview.vercel.app"), "other")
        self.assertEqual(sec.classify_origin("http://127.0.0.1:3000"), "local_ui")


if __name__ == "__main__":
    unittest.main()
