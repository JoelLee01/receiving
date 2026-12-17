from __future__ import annotations

import json
import math
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Literal

import numpy as np
import psutil
import pymupdf
from PIL import Image

BackendPath = Path(__file__).resolve().parents[1]
StoragePath = BackendPath / "storage"
RenderedPath = StoragePath / "temporary" / "rendered"
ProcessedPath = StoragePath / "results" / "preprocessed"
OCRResultsPath = StoragePath / "results" / "ocr"
OCREditsPath = StoragePath / "results" / "ocr-edits"

OCRDPI = Literal[200, 300, 400]
OCRSource = Literal["rendered", "processed"]
OCR_VERSION = "PP-OCRv5"
OCR_LANGUAGE = "korean"

_engine: Any | None = None
_engine_lock = threading.Lock()
_engine_init_ms: float | None = None
_resolved_device: str | None = None


def resolve_ocr_device() -> str:
    """Pick OCR device. Respects PADDLEOCR_DEVICE=cpu|gpu; otherwise auto GPU if usable."""
    global _resolved_device
    if _resolved_device is not None:
        return _resolved_device
    explicit = (os.getenv("PADDLEOCR_DEVICE") or "").strip().lower()
    if explicit in {"cpu", "gpu"}:
        _resolved_device = explicit
        return _resolved_device
    # auto
    try:
        import paddle

        if paddle.is_compiled_with_cuda() and paddle.device.cuda.device_count() > 0:
            # Smoke-check a tiny tensor so silent CUDA fallback is visible.
            paddle.to_tensor([1.0])
            _resolved_device = "gpu"
            return _resolved_device
    except Exception:
        pass
    _resolved_device = "cpu"
    return _resolved_device


# Back-compat alias used in saved manifests (resolved lazily on first engine use).
OCR_DEVICE = (os.getenv("PADDLEOCR_DEVICE") or "auto").lower()


def get_engine() -> Any:
    global _engine, _engine_init_ms, OCR_DEVICE
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                from paddleocr import PaddleOCR

                device = resolve_ocr_device()
                OCR_DEVICE = device
                started = time.perf_counter()
                _engine = PaddleOCR(
                    ocr_version=OCR_VERSION,
                    lang=OCR_LANGUAGE,
                    device=device,
                    use_doc_orientation_classify=False,
                    use_doc_unwarping=False,
                    use_textline_orientation=False,
                )
                _engine_init_ms = round((time.perf_counter() - started) * 1000, 2)
                print(
                    f"[ocr] engine ready device={device} init_ms={_engine_init_ms}",
                    flush=True,
                )
    return _engine


def get_engine_init_ms() -> float | None:
    return _engine_init_ms


def warmup_engine() -> dict[str, Any]:
    """Initialize OCR engine once (safe to call at API startup)."""
    device = resolve_ocr_device()
    get_engine()
    return {
        "device": device,
        "init_ms": _engine_init_ms,
        "ocr_version": OCR_VERSION,
        "language": OCR_LANGUAGE,
    }


def _json_safe(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return _json_safe(value.item())
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _parsed_items(raw_result: dict[str, Any]) -> list[dict[str, Any]]:
    result_data = raw_result.get("res", raw_result)
    texts = result_data.get("rec_texts") or []
    scores = result_data.get("rec_scores") or []
    polygons = result_data.get("dt_polys")
    if polygons is None:
        polygons = result_data.get("rec_polys")
    polygons = [] if polygons is None else polygons

    items: list[dict[str, Any]] = []
    for index, text in enumerate(texts):
        polygon: list[list[float]] = []
        if index < len(polygons):
            polygon = [
                [float(point[0]), float(point[1])]
                for point in np.asarray(polygons[index]).reshape(-1, 2)
            ]
        if polygon:
            x_values = [point[0] for point in polygon]
            y_values = [point[1] for point in polygon]
            bbox = [min(x_values), min(y_values), max(x_values), max(y_values)]
        else:
            bbox = [0.0, 0.0, 0.0, 0.0]

        confidence = float(scores[index]) if index < len(scores) else 0.0
        items.append(
            {
                "item_id": index,
                "text": str(text),
                "confidence": confidence if math.isfinite(confidence) else 0.0,
                "bbox": bbox,
                "polygon": polygon,
            }
        )
    return items


def _image_path(document_id: str, dpi: OCRDPI, source: OCRSource, page_number: int) -> Path:
    page_name = f"page-{page_number:04d}.png"
    if source == "rendered":
        return RenderedPath / document_id / str(dpi) / page_name
    return ProcessedPath / document_id / str(dpi) / page_name


def _run_page(
    *,
    engine: Any,
    run_id: str,
    document_id: str,
    filename: str,
    dpi: OCRDPI,
    source: OCRSource,
    page_number: int,
    image_path: Path,
) -> dict[str, Any]:
    with Image.open(image_path) as image:
        image_width, image_height = image.size
    process = psutil.Process(os.getpid())
    rss_before = process.memory_info().rss
    started_at = time.perf_counter()
    predictions = engine.predict(str(image_path))
    elapsed_ms = round((time.perf_counter() - started_at) * 1000, 2)
    rss_after = process.memory_info().rss

    if predictions:
        raw_result = _json_safe(predictions[0].json)
    else:
        raw_result = {"res": {"rec_texts": [], "rec_scores": [], "dt_polys": []}}
    items = _parsed_items(raw_result)

    saved_result = {
        "run_id": run_id,
        "document_id": document_id,
        "filename": filename,
        "page": page_number,
        "dpi": dpi,
        "source": source,
        "ocr_version": OCR_VERSION,
        "language": OCR_LANGUAGE,
        "device": OCR_DEVICE,
        "image_width": image_width,
        "image_height": image_height,
        "elapsed_ms": elapsed_ms,
        "rss_before_bytes": rss_before,
        "rss_after_bytes": rss_after,
        "items": items,
        "raw": raw_result,
    }
    result_path = OCRResultsPath / run_id / document_id / source / str(dpi) / f"page-{page_number:04d}.json"
    result_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = result_path.with_suffix(".json.tmp")
    temporary_path.write_text(json.dumps(saved_result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    temporary_path.replace(result_path)

    return {
        "page": page_number,
        "item_count": len(items),
        "image_width": image_width,
        "image_height": image_height,
        "elapsed_ms": elapsed_ms,
        "rss_before_bytes": rss_before,
        "rss_after_bytes": rss_after,
        "result_url": f"/api/ocr/runs/{run_id}/documents/{document_id}/pages/{page_number}?dpi={dpi}&source={source}",
    }


def _render_missing_pages(
    *,
    document_id: str,
    pdf_path: Path,
    dpi: OCRDPI,
    source: OCRSource,
) -> tuple[int, float, list[Path]]:
    """Render missing page images. Returns (page_count, render_ms, image_paths)."""
    if source != "rendered":
        with pymupdf.open(pdf_path) as pdf:
            page_count = pdf.page_count
        paths = [_image_path(document_id, dpi, source, page) for page in range(1, page_count + 1)]
        return page_count, 0.0, paths

    started = time.perf_counter()
    image_paths: list[Path] = []
    with pymupdf.open(pdf_path) as pdf:
        page_count = pdf.page_count
        for page_index, page in enumerate(pdf):
            page_number = page_index + 1
            image_path = _image_path(document_id, dpi, source, page_number)
            if not image_path.is_file():
                image_path.parent.mkdir(parents=True, exist_ok=True)
                page.get_pixmap(dpi=dpi, alpha=False).save(image_path)
            image_paths.append(image_path)
    return page_count, round((time.perf_counter() - started) * 1000, 2), image_paths


def run_ocr_batch(
    *,
    run_id: str,
    documents: list[tuple[str, str, Path]],
    dpis: list[OCRDPI],
    source: OCRSource,
) -> dict[str, Any]:
    init_started = time.perf_counter()
    engine = get_engine()
    engine_ready_ms = round((time.perf_counter() - init_started) * 1000, 2)
    batch_started_at = time.perf_counter()
    process = psutil.Process(os.getpid())
    peak_rss = process.memory_info().rss
    document_results: list[dict[str, Any]] = []
    timing = {
        "engine_reuse_or_ready_ms": engine_ready_ms,
        "engine_init_ms": _engine_init_ms,
        "pdf_load_ms": 0.0,
        "render_ms": 0.0,
        "ocr_infer_ms": 0.0,
        "save_ms": 0.0,
        "device": resolve_ocr_device(),
    }

    for document_id, filename, pdf_path in documents:
        dpi_results: list[dict[str, Any]] = []
        load_started = time.perf_counter()
        # page_count via lightweight open inside render helper
        timing["pdf_load_ms"] = round(
            timing["pdf_load_ms"] + (time.perf_counter() - load_started) * 1000,
            2,
        )
        for dpi in dpis:
            page_count, render_ms, image_paths = _render_missing_pages(
                document_id=document_id,
                pdf_path=pdf_path,
                dpi=dpi,
                source=source,
            )
            timing["render_ms"] = round(timing["render_ms"] + render_ms, 2)
            page_results: list[dict[str, Any]] = []
            for page_number, image_path in enumerate(image_paths, start=1):
                if not image_path.is_file():
                    page_results.append(
                        {
                            "page": page_number,
                            "error": "전처리 이미지가 없습니다. 먼저 해당 DPI 페이지를 전처리해 주세요.",
                        }
                    )
                    continue
                try:
                    save_started = time.perf_counter()
                    result = _run_page(
                        engine=engine,
                        run_id=run_id,
                        document_id=document_id,
                        filename=filename,
                        dpi=dpi,
                        source=source,
                        page_number=page_number,
                        image_path=image_path,
                    )
                    # _run_page already includes infer elapsed; approximate save as residual.
                    timing["ocr_infer_ms"] = round(
                        timing["ocr_infer_ms"] + float(result.get("elapsed_ms") or 0),
                        2,
                    )
                    timing["save_ms"] = round(
                        timing["save_ms"]
                        + max(
                            0.0,
                            (time.perf_counter() - save_started) * 1000
                            - float(result.get("elapsed_ms") or 0),
                        ),
                        2,
                    )
                    peak_rss = max(peak_rss, result["rss_after_bytes"])
                    page_results.append(result)
                except Exception as exc:
                    page_results.append({"page": page_number, "error": str(exc)})
            dpi_results.append({"dpi": dpi, "pages": page_results})
        document_results.append(
            {
                "document_id": document_id,
                "filename": filename,
                "page_count": page_count,
                "dpis": dpi_results,
            }
        )

    total_ms = round((time.perf_counter() - batch_started_at) * 1000, 2)
    timing["total_ms"] = total_ms
    print(
        "[ocr] batch "
        f"docs={len(documents)} device={timing['device']} "
        f"total_ms={total_ms} render_ms={timing['render_ms']} "
        f"infer_ms={timing['ocr_infer_ms']} init_ms={timing['engine_init_ms']}",
        flush=True,
    )
    summary = {
        "run_id": run_id,
        "source": source,
        "ocr_version": OCR_VERSION,
        "model": "korean_PP-OCRv5_mobile_rec",
        "device": resolve_ocr_device(),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_ms": total_ms,
        "peak_rss_bytes": peak_rss,
        "timing": timing,
        "documents": document_results,
    }
    run_directory = OCRResultsPath / run_id
    run_directory.mkdir(parents=True, exist_ok=True)
    manifest_path = run_directory / "manifest.json"
    temporary_path = manifest_path.with_suffix(".json.tmp")
    temporary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary_path.replace(manifest_path)
    return summary


def list_ocr_runs(document_id: str) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    if not OCRResultsPath.exists():
        return runs
    for run_directory in OCRResultsPath.iterdir():
        manifest_path = run_directory / "manifest.json"
        if not manifest_path.is_file():
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if any(document.get("document_id") == document_id for document in manifest.get("documents", [])):
            runs.append(manifest)
    return sorted(runs, key=lambda manifest: manifest.get("created_at", ""), reverse=True)


def get_ocr_page(run_id: str, document_id: str, dpi: OCRDPI, source: OCRSource, page_number: int) -> dict[str, Any]:
    result_path = OCRResultsPath / run_id / document_id / source / str(dpi) / f"page-{page_number:04d}.json"
    if not result_path.is_file():
        raise FileNotFoundError("OCR 결과가 없습니다.")
    result = json.loads(result_path.read_text(encoding="utf-8"))

    edit_path = OCREditsPath / run_id / document_id / source / str(dpi) / f"page-{page_number:04d}.json"
    edits = json.loads(edit_path.read_text(encoding="utf-8")) if edit_path.is_file() else None
    return {"result": result, "edits": edits}


def save_ocr_edits(
    run_id: str,
    document_id: str,
    dpi: OCRDPI,
    source: OCRSource,
    page_number: int,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    result_path = OCRResultsPath / run_id / document_id / source / str(dpi) / f"page-{page_number:04d}.json"
    if not result_path.is_file():
        raise FileNotFoundError("수정할 원본 OCR 결과가 없습니다.")

    edit_data = {
        "run_id": run_id,
        "document_id": document_id,
        "dpi": dpi,
        "source": source,
        "page": page_number,
        "items": items,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    edit_path = OCREditsPath / run_id / document_id / source / str(dpi) / f"page-{page_number:04d}.json"
    edit_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = edit_path.with_suffix(".json.tmp")
    temporary_path.write_text(json.dumps(edit_data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary_path.replace(edit_path)
    return edit_data


def delete_ocr_results_for_document(document_id: str) -> None:
    import shutil

    if OCRResultsPath.exists():
        for run_directory in OCRResultsPath.iterdir():
            shutil.rmtree(run_directory / document_id, ignore_errors=True)
            manifest_path = run_directory / "manifest.json"
            if manifest_path.is_file():
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest["documents"] = [
                    document for document in manifest.get("documents", [])
                    if document.get("document_id") != document_id
                ]
                if manifest["documents"]:
                    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
                else:
                    shutil.rmtree(run_directory, ignore_errors=True)
    if OCREditsPath.exists():
        for run_directory in OCREditsPath.iterdir():
            shutil.rmtree(run_directory / document_id, ignore_errors=True)
            if not any(run_directory.iterdir()):
                shutil.rmtree(run_directory, ignore_errors=True)