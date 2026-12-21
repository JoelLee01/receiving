"""Tests for atomic_io.ensure_directory storage-safe directory creation."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app import atomic_io


class EnsureDirectoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_missing_path_creates_directory(self) -> None:
        target = self.root / "results" / "ocr-status"
        out = atomic_io.ensure_directory(target)
        self.assertEqual(out, target)
        self.assertTrue(target.is_dir())

    def test_existing_directory_passes(self) -> None:
        target = self.root / "ocr-status"
        target.mkdir()
        marker = target / "keep.txt"
        marker.write_text("x", encoding="utf-8")
        out = atomic_io.ensure_directory(target)
        self.assertTrue(out.is_dir())
        self.assertEqual(marker.read_text(encoding="utf-8"), "x")

    def test_empty_file_renamed_then_directory(self) -> None:
        target = self.root / "ocr-status"
        target.write_bytes(b"")
        out = atomic_io.ensure_directory(target)
        self.assertTrue(out.is_dir())
        backups = list(self.root.glob("ocr-status.filebak-*"))
        self.assertEqual(len(backups), 1)
        self.assertTrue(backups[0].is_file())
        self.assertEqual(backups[0].stat().st_size, 0)

    def test_nonempty_file_raises_without_change(self) -> None:
        target = self.root / "ocr-status"
        target.write_text("payload", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            atomic_io.ensure_directory(target)
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_text(encoding="utf-8"), "payload")
        self.assertEqual(list(self.root.glob("ocr-status.filebak-*")), [])

    def test_backup_name_collision_does_not_overwrite(self) -> None:
        target = self.root / "ocr-status"
        target.write_bytes(b"")
        existing_backup = self.root / "ocr-status.filebak-deadbeef"
        existing_backup.write_text("preserve-me", encoding="utf-8")

        # Force first candidate to collide, then succeed with a new uuid.
        calls = {"n": 0}
        real_uuid4 = atomic_io.uuid.uuid4

        class _Hex:
            def __init__(self, value: str) -> None:
                self.hex = value

        def fake_uuid4():
            calls["n"] += 1
            if calls["n"] == 1:
                return _Hex("deadbeefdeadbeefdeadbeefdeadbeef")
            return real_uuid4()

        original = atomic_io.uuid.uuid4
        atomic_io.uuid.uuid4 = fake_uuid4  # type: ignore[assignment]
        try:
            out = atomic_io.ensure_directory(target)
        finally:
            atomic_io.uuid.uuid4 = original  # type: ignore[assignment]

        self.assertTrue(out.is_dir())
        self.assertEqual(existing_backup.read_text(encoding="utf-8"), "preserve-me")
        backups = [p for p in self.root.glob("ocr-status.filebak-*") if p != existing_backup]
        self.assertEqual(len(backups), 1)

    def test_parent_is_file_raises_without_change(self) -> None:
        parent = self.root / "results"
        parent.write_bytes(b"")
        target = parent / "ocr-status"
        with self.assertRaises(NotADirectoryError):
            atomic_io.ensure_directory(target)
        self.assertTrue(parent.is_file())
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
