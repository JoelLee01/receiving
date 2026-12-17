"""Permanent learning store (survives test-session reset / browser refresh).

Temporary work data stays under storage/originals, storage/orders, storage/results/*
(except the legacy learning folders which are migrated here).
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any


BackendPath = Path(__file__).resolve().parents[1]
StoragePath = BackendPath / "storage"
LearningPath = StoragePath / "learning"
LearningAliasPath = LearningPath / "supplier-aliases"
LearningMemoryPath = LearningPath / "product-field-memory"

LEGACY_ALIAS = StoragePath / "results" / "supplier-aliases"
LEGACY_MEMORY = StoragePath / "results" / "product-field-memory"

# Work/session paths cleared by test reset / refresh (never includes LearningPath).
SESSION_TEMP_NOTES = [
    "장끼 PDF (storage/originals)",
    "ZIP 업로드 (storage/uploads/zips)",
    "발주 엑셀 (storage/orders)",
    "OCR 결과·구조화·검수 sidecar (storage/results/ocr*)",
    "렌더·전처리 임시 파일 (storage/temporary, results/preprocessed)",
    "pipeline / match / receiving / export",
]

SESSION_PRESERVE_NOTES = [
    "storage/learning/supplier-aliases",
    "storage/learning/product-field-memory",
    "option-rules.json (색상·사이즈 확정 규칙)",
    "product-name-links.json (거래처별 상품명 alias)",
    "product-code-links.json (거래처별 상품코드 연결)",
    "프로그램 설정·OCR 모델·코드",
]


def _copy_file_if_missing(src: Path, dst: Path) -> bool:
    if not src.is_file():
        return False
    if dst.is_file():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


def ensure_learning_store() -> dict[str, Any]:
    """Create learning dirs and copy legacy learning files once (no deletes)."""
    LearningAliasPath.mkdir(parents=True, exist_ok=True)
    LearningMemoryPath.mkdir(parents=True, exist_ok=True)

    migrated: list[str] = []
    if _copy_file_if_missing(LEGACY_ALIAS / "aliases.json", LearningAliasPath / "aliases.json"):
        migrated.append("supplier-aliases/aliases.json")
    if _copy_file_if_missing(LEGACY_MEMORY / "memory.json", LearningMemoryPath / "memory.json"):
        migrated.append("product-field-memory/memory.json")
    if _copy_file_if_missing(
        LEGACY_MEMORY / "option-rules.json",
        LearningMemoryPath / "option-rules.json",
    ):
        migrated.append("product-field-memory/option-rules.json")

    return {
        "learning_path": str(LearningPath),
        "alias_path": str(LearningAliasPath),
        "memory_path": str(LearningMemoryPath),
        "migrated_from_legacy": migrated,
        "legacy_left_in_place": [
            str(LEGACY_ALIAS),
            str(LEGACY_MEMORY),
        ],
    }


def learning_status() -> dict[str, Any]:
    ensure_learning_store()
    alias = LearningAliasPath / "aliases.json"
    memory = LearningMemoryPath / "memory.json"
    rules = LearningMemoryPath / "option-rules.json"
    alias_count = 0
    memory_count = 0
    rules_count = 0
    try:
        import json

        if alias.is_file():
            alias_count = len(json.loads(alias.read_text(encoding="utf-8")).get("entries") or [])
        if memory.is_file():
            memory_count = len(json.loads(memory.read_text(encoding="utf-8")).get("entries") or [])
        if rules.is_file():
            rules_count = len(json.loads(rules.read_text(encoding="utf-8")).get("rules") or [])
    except (OSError, ValueError, TypeError):
        pass
    return {
        "path": str(LearningPath),
        "supplier_alias_entries": alias_count,
        "product_field_entries": memory_count,
        "option_rules": rules_count,
        "files": {
            "aliases": alias.is_file(),
            "memory": memory.is_file(),
            "option_rules": rules.is_file(),
        },
    }


ensure_learning_store()
