"""Benchmark OCR batch speed (CPU vs GPU) on local originals. Does not delete learning data."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

Backend = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Backend))

from app.ocr import RenderedPath, resolve_ocr_device, run_ocr_batch, warmup_engine  # noqa: E402


def list_pdfs(limit: int, source_dir: Path | None = None) -> list[tuple[str, str, Path]]:
    import uuid

    # Prefer explicit source (e.g. project data/*.pdf). Fall back to storage originals.
    candidates: list[Path] = []
    if source_dir and source_dir.exists():
        candidates = sorted(source_dir.glob("*.pdf"))
    if not candidates:
        root = Backend / "storage" / "originals"
        if root.exists():
            for path in sorted(root.glob("*__*.pdf")):
                document_id, _, filename = path.name.partition("__")
                candidates.append(path)
            docs = []
            for path in candidates[:limit]:
                document_id, _, filename = path.name.partition("__")
                docs.append((document_id, filename or path.name, path))
            return docs

    docs: list[tuple[str, str, Path]] = []
    for path in candidates[:limit]:
        docs.append((str(uuid.uuid4()), path.name, path))
    return docs


def clear_renders(docs: list[tuple[str, str, Path]], dpi: int = 200) -> None:
    import shutil

    for document_id, _filename, _path in docs:
        target = RenderedPath / document_id / str(dpi)
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=19)
    parser.add_argument("--device", choices=["cpu", "gpu", "auto"], default="auto")
    parser.add_argument("--force-render", action="store_true", help="Delete rendered PNGs first")
    parser.add_argument(
        "--source-dir",
        type=str,
        default=str(Backend.parent / "data"),
        help="Folder of raw PDFs (default: project/data)",
    )
    args = parser.parse_args()

    if args.device != "auto":
        os.environ["PADDLEOCR_DEVICE"] = args.device
    else:
        os.environ.pop("PADDLEOCR_DEVICE", None)

    # Reset cached device resolution inside module
    import app.ocr as ocr_mod

    ocr_mod._resolved_device = None
    ocr_mod._engine = None
    ocr_mod._engine_init_ms = None

    docs = list_pdfs(args.limit, Path(args.source_dir))
    if not docs:
        print("No PDFs in storage/originals")
        return

    print(f"docs={len(docs)} env_device={os.getenv('PADDLEOCR_DEVICE')} resolved={resolve_ocr_device()}")
    if args.force_render:
        clear_renders(docs)
        print("cleared rendered pages")

    warm = warmup_engine()
    print("warmup", warm)

    run_id = f"bench-{int(time.time())}"
    started = time.perf_counter()
    summary = run_ocr_batch(run_id=run_id, documents=docs, dpis=[200], source="rendered")
    wall = round((time.perf_counter() - started) * 1000, 2)
    timing = summary.get("timing") or {}
    print("=== RESULT ===")
    print(f"wall_ms={wall}")
    print(f"manifest_elapsed_ms={summary.get('elapsed_ms')}")
    print(f"device={summary.get('device')}")
    print(f"timing={timing}")
    print(f"avg_ms_per_doc={round(wall / len(docs), 2)}")
    print(f"peak_rss_mb={round((summary.get('peak_rss_bytes') or 0) / (1024 * 1024), 1)}")


if __name__ == "__main__":
    main()
