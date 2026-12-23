"""OCR worker selection stays serial on low-RAM PCs and parallel when resources allow."""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app import ocr


class OcrWorkerPolicyTests(unittest.TestCase):
    def tearDown(self) -> None:
        os.environ.pop("OCR_WORKERS", None)
        os.environ.pop("OCR_CPU_THREADS", None)

    def test_explicit_workers_win(self) -> None:
        os.environ["OCR_WORKERS"] = "3"
        self.assertEqual(ocr.ocr_infer_workers(), 3)

    def test_low_ram_stays_serial(self) -> None:
        memory = SimpleNamespace(total=4 * 1024**3, available=1500 * 1024**2)
        with patch.object(ocr.psutil, "virtual_memory", return_value=memory), patch.object(
            ocr.psutil, "cpu_count", return_value=4
        ):
            self.assertEqual(ocr.ocr_infer_workers(), 1)
            self.assertEqual(ocr.ocr_cpu_threads(), 4)

    def test_capable_pc_uses_two_workers(self) -> None:
        memory = SimpleNamespace(total=16 * 1024**3, available=8 * 1024**3)
        with patch.object(ocr.psutil, "virtual_memory", return_value=memory), patch.object(
            ocr.psutil, "cpu_count", return_value=6
        ):
            self.assertEqual(ocr.ocr_infer_workers(), 2)
            self.assertIsNone(ocr.ocr_cpu_threads())

    def test_busy_memory_stays_serial(self) -> None:
        memory = SimpleNamespace(total=16 * 1024**3, available=1 * 1024**3)
        with patch.object(ocr.psutil, "virtual_memory", return_value=memory), patch.object(
            ocr.psutil, "cpu_count", return_value=6
        ):
            self.assertEqual(ocr.ocr_infer_workers(), 1)
