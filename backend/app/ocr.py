from __future__ import annotations

import json
import math
import os
import queue
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Literal

import numpy as np
import psutil
import pymupdf
from PIL import Image

from .atomic_io import ensure_directory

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
# Long-edge cap for predict input only (UI PNG stays full DPI). 0 disables.
# 1280 keeps janggi text readable while cutting CPU pixels vs 1800.
_DEFAULT_OCR_MAX_SIDE = 1280
# Portable agent ships CPU-only Paddle — server_det is too heavy for daily full replace.
_TEXT_DET_MODEL = "PP-OCRv5_mobile_det"
_TEXT_REC_MODEL = "korean_PP-OCRv5_mobile_rec"

_engine: Any | None = None
_engine_lock = threading.Lock()
_engine_init_ms: float | None = None
_resolved_device: str | None = None
_extra_engines: list[Any] = []


def ocr_max_side() -> int:
    raw = (os.getenv("OCR_MAX_SIDE") or str(_DEFAULT_OCR_MAX_SIDE)).strip()
    try:
        value = int(raw)
    except ValueError:
        value = _DEFAULT_OCR_MAX_SIDE
    return max(0, value)


def ocr_infer_workers() -> int:
    """Parallel page OCR workers.

    OCR_WORKERS overrides. Otherwise use 2 engines only when the PC has enough
    RAM and cores; 4GB machines stay at 1 so a second model does not swap.
    """
    explicit = (os.getenv("OCR_WORKERS") or "").strip()
    if explicit:
        try:
            return max(1, min(4, int(explicit)))
        except ValueError:
            pass
    try:
        memory = psutil.virtual_memory()
        cores = psutil.cpu_count(logical=False) or os.cpu_count() or 1
        enough_ram = memory.total >= 8 * (1024**3) and memory.available >= 2 * (1024**3)
        if enough_ram and cores >= 4:
            return 2
    except Exception:
        pass
    return 1


def ocr_cpu_threads() -> int | None:
    """CPU threads per OCR engine. None keeps the PaddleOCR default."""
    explicit = (os.getenv("OCR_CPU_THREADS") or "").strip()
    if explicit:
        try:
            return max(1, min(16, int(explicit)))
        except ValueError:
            pass
    try:
        total = psutil.virtual_memory().total
        # Low-RAM PCs: Paddle's default of 10 threads oversubscribes small CPUs.
        if total <= int(6.5 * (1024**3)):
            cores = psutil.cpu_count(logical=False) or os.cpu_count() or 2
            return max(1, min(4, int(cores)))
    except Exception:
        pass
    return None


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


def _new_paddle_engine() -> Any:
    from paddleocr import PaddleOCR

    device = resolve_ocr_device()
    kwargs: dict[str, Any] = {
        "ocr_version": OCR_VERSION,
        "lang": OCR_LANGUAGE,
        "device": device,
        "text_detection_model_name": _TEXT_DET_MODEL,
        "text_recognition_model_name": _TEXT_REC_MODEL,
        "use_doc_orientation_classify": False,
        "use_doc_unwarping": False,
        "use_textline_orientation": False,
        # Match OCR_MAX_SIDE so det does not upscale our already-resized input.
        "text_det_limit_side_len": ocr_max_side() or 1280,
        "text_det_limit_type": "max",
    }
    threads = ocr_cpu_threads()
    if threads is not None:
        kwargs["cpu_threads"] = threads
    return PaddleOCR(**kwargs)


def get_engine() -> Any:
    global _engine, _engine_init_ms, OCR_DEVICE
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                device = resolve_ocr_device()
                OCR_DEVICE = device
                started = time.perf_counter()
                _engine = _new_paddle_engine()
                _engine_init_ms = round((time.perf_counter() - started) * 1000, 2)
                print(
                    f"[ocr] engine ready device={device} init_ms={_engine_init_ms} "
                    f"workers={ocr_infer_workers()} cpu_threads={ocr_cpu_threads()}",
                    flush=True,
                )
    return _engine


def _engine_pool(size: int) -> list[Any]:
    """Return `size` engines (primary + extras). Safe for one-thread-per-engine use."""
    global _extra_engines
    primary = get_engine()
    if size <= 1:
        return [primary]
    needed = size - 1 - len(_extra_engines)
    for _ in range(max(0, needed)):
        started = time.perf_counter()
        engine = _new_paddle_engine()
        _extra_engines.append(engine)
        print(
            f"[ocr] extra engine ready device={resolve_ocr_device()} "
            f"init_ms={round((time.perf_counter() - started) * 1000, 2)}",
            flush=True,
        )
    return [primary, *_extra_engines[: size - 1]]


def get_engine_init_ms() -> float | None:
    return _engine_init_ms


def warmup_engine() -> dict[str, Any]:
    """Initialize OCR engine once (safe to call at API startup)."""
    device = resolve_ocr_device()
    get_engine()
    workers = ocr_infer_workers()
    if workers > 1:
        _engine_pool(workers)
    return {
        "device": device,
        "init_ms": _engine_init_ms,
        "ocr_version": OCR_VERSION,
        "language": OCR_LANGUAGE,
        "workers": workers,
        "max_side": ocr_max_side(),
        "cpu_threads": ocr_cpu_threads(),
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


def _pixmap_to_rgb_array(pixmap: Any) -> np.ndarray:
    """Convert a PyMuPDF pixmap to contiguous RGB uint8 array (H, W, 3)."""
    channels = int(pixmap.n)
    array = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(pixmap.height, pixmap.width, channels)
    if channels == 1:
        array = np.stack([array[:, :, 0]] * 3, axis=-1)
    elif channels == 4:
        array = array[:, :, :3]
    return np.ascontiguousarray(array)


def _load_rgb_array(image_path: Path) -> np.ndarray:
    with Image.open(image_path) as image:
        return np.ascontiguousarray(np.asarray(image.convert("RGB")))


def _prepare_ocr_array(image: np.ndarray) -> tuple[np.ndarray, float, int, int]:
    """Resize for predict only. Returns (ocr_array, scale_to_original, orig_w, orig_h)."""
    if image.ndim == 2:
        image = np.stack([image] * 3, axis=-1)
    elif image.shape[-1] == 4:
        image = image[:, :, :3]
    image = np.ascontiguousarray(image)
    height, width = image.shape[:2]
    max_side = ocr_max_side()
    long_side = max(height, width)
    if max_side <= 0 or long_side <= max_side:
        return image, 1.0, width, height
    scale = max_side / float(long_side)
    new_w = max(1, int(round(width * scale)))
    new_h = max(1, int(round(height * scale)))
    resample = getattr(getattr(Image, "Resampling", Image), "BILINEAR", Image.BILINEAR)
    resized = np.ascontiguousarray(
        np.asarray(Image.fromarray(image).resize((new_w, new_h), resample))
    )
    # Multiply OCR coords by this to map back onto the full-resolution UI image.
    return resized, (width / float(new_w)), width, height


def _scale_items_to_original(items: list[dict[str, Any]], scale_to_original: float) -> list[dict[str, Any]]:
    if scale_to_original == 1.0:
        return items
    scaled: list[dict[str, Any]] = []
    for item in items:
        bbox = item.get("bbox") or [0.0, 0.0, 0.0, 0.0]
        polygon = item.get("polygon") or []
        scaled.append(
            {
                **item,
                "bbox": [float(v) * scale_to_original for v in bbox],
                "polygon": [
                    [float(point[0]) * scale_to_original, float(point[1]) * scale_to_original]
                    for point in polygon
                ],
            }
        )
    return scaled


def _predict_array(engine: Any, image: np.ndarray) -> Any:
    """Run predict on an in-memory RGB array; fall back to temp path if needed."""
    try:
        return engine.predict(image)
    except Exception:
        # Some PaddleOCR builds only accept file paths.
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
            temp_path = Path(handle.name)
        try:
            Image.fromarray(image).save(temp_path)
            return engine.predict(str(temp_path))
        finally:
            temp_path.unlink(missing_ok=True)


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
    image_array: np.ndarray | None = None,
) -> dict[str, Any]:
    if image_array is not None:
        rgb = image_array
    else:
        rgb = _load_rgb_array(image_path)
    ocr_input, scale_to_original, image_width, image_height = _prepare_ocr_array(rgb)

    process = psutil.Process(os.getpid())
    rss_before = process.memory_info().rss
    started_at = time.perf_counter()
    predictions = _predict_array(engine, ocr_input)
    elapsed_ms = round((time.perf_counter() - started_at) * 1000, 2)
    rss_after = process.memory_info().rss

    if predictions:
        raw_result = _json_safe(predictions[0].json)
    else:
        raw_result = {"res": {"rec_texts": [], "rec_scores": [], "dt_polys": []}}
    items = _scale_items_to_original(_parsed_items(raw_result), scale_to_original)

    # Omit bulky `raw` from disk — items already carry text/bbox for the pipeline.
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
        "ocr_max_side": ocr_max_side(),
        "ocr_input_width": int(ocr_input.shape[1]),
        "ocr_input_height": int(ocr_input.shape[0]),
        "elapsed_ms": elapsed_ms,
        "rss_before_bytes": rss_before,
        "rss_after_bytes": rss_after,
        "items": items,
    }
    result_path = OCRResultsPath / run_id / document_id / source / str(dpi) / f"page-{page_number:04d}.json"
    ensure_directory(result_path.parent)
    temporary_path = result_path.with_suffix(".json.tmp")
    temporary_path.write_text(
        json.dumps(saved_result, ensure_ascii=False, separators=(",", ":"), allow_nan=False),
        encoding="utf-8",
    )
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


def _render_one_page_image(
    *,
    pdf_path: Path,
    dpi: OCRDPI,
    page_number: int,
    image_path: Path,
) -> np.ndarray:
    """Render a single PDF page to PNG (UI) and return RGB array for OCR."""
    ensure_directory(image_path.parent)
    with pymupdf.open(pdf_path) as pdf:
        pixmap = pdf[page_number - 1].get_pixmap(dpi=dpi, alpha=False)
        rgb = _pixmap_to_rgb_array(pixmap)
        pixmap.save(image_path)
        return rgb


def _render_missing_pages(
    *,
    document_id: str,
    pdf_path: Path,
    dpi: OCRDPI,
    source: OCRSource,
) -> tuple[int, float, list[Path], dict[int, np.ndarray]]:
    """Render missing page images. Returns (page_count, render_ms, image_paths, arrays_by_page)."""
    arrays_by_page: dict[int, np.ndarray] = {}
    if source != "rendered":
        with pymupdf.open(pdf_path) as pdf:
            page_count = pdf.page_count
        paths = [_image_path(document_id, dpi, source, page) for page in range(1, page_count + 1)]
        return page_count, 0.0, paths, arrays_by_page

    started = time.perf_counter()
    with pymupdf.open(pdf_path) as pdf:
        page_count = pdf.page_count
    image_paths = [_image_path(document_id, dpi, source, page) for page in range(1, page_count + 1)]
    missing = [
        (page_number, image_path)
        for page_number, image_path in enumerate(image_paths, start=1)
        if not image_path.is_file()
    ]
    if missing:
        # Parallel page rasterization — OCR inference stays serial on the shared engine.
        cpu = os.cpu_count() or 4
        workers = min(8, cpu, len(missing))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(
                    _render_one_page_image,
                    pdf_path=pdf_path,
                    dpi=dpi,
                    page_number=page_number,
                    image_path=image_path,
                ): page_number
                for page_number, image_path in missing
            }
            for fut, page_number in futures.items():
                arrays_by_page[page_number] = fut.result()
    return page_count, round((time.perf_counter() - started) * 1000, 2), image_paths, arrays_by_page


def run_ocr_batch(
    *,
    run_id: str,
    documents: list[tuple[str, str, Path]],
    dpis: list[OCRDPI],
    source: OCRSource,
) -> dict[str, Any]:
    init_started = time.perf_counter()
    workers = ocr_infer_workers()
    engines = _engine_pool(workers)
    engine_ready_ms = round((time.perf_counter() - init_started) * 1000, 2)
    batch_started_at = time.perf_counter()
    process = psutil.Process(os.getpid())
    peak_rss = process.memory_info().rss
    max_side = ocr_max_side()
    page_infer_count = 0
    timing = {
        "engine_reuse_or_ready_ms": engine_ready_ms,
        "engine_init_ms": _engine_init_ms,
        "pdf_load_ms": 0.0,
        "render_ms": 0.0,
        "ocr_infer_ms": 0.0,
        "save_ms": 0.0,
        "device": resolve_ocr_device(),
        "max_side": max_side,
        "workers": workers,
        "pages": 0,
        "avg_infer_ms": 0.0,
    }

    # Doc scaffolding + flat page jobs (parallelize across docs; typical day = many 1-page PDFs).
    doc_meta: list[dict[str, Any]] = []
    jobs: list[dict[str, Any]] = []
    for document_id, filename, pdf_path in documents:
        dpi_blocks: dict[int, dict[str, Any]] = {}
        page_count = 0
        for dpi in dpis:
            page_count, render_ms, image_paths, arrays_by_page = _render_missing_pages(
                document_id=document_id,
                pdf_path=pdf_path,
                dpi=dpi,
                source=source,
            )
            timing["render_ms"] = round(timing["render_ms"] + render_ms, 2)
            pages_out: list[dict[str, Any] | None] = [None] * len(image_paths)
            for index, image_path in enumerate(image_paths):
                page_number = index + 1
                page_array = arrays_by_page.pop(page_number, None)
                if page_array is None and not image_path.is_file():
                    pages_out[index] = {
                        "page": page_number,
                        "error": "전처리 이미지가 없습니다. 먼저 해당 DPI 페이지를 전처리해 주세요.",
                    }
                    continue
                jobs.append(
                    {
                        "document_id": document_id,
                        "filename": filename,
                        "dpi": dpi,
                        "page_number": page_number,
                        "page_index": index,
                        "image_path": image_path,
                        "image_array": page_array,
                    }
                )
            dpi_blocks[int(dpi)] = {"dpi": dpi, "pages": pages_out}
        doc_meta.append(
            {
                "document_id": document_id,
                "filename": filename,
                "page_count": page_count,
                "dpi_blocks": dpi_blocks,
            }
        )

    engine_q: queue.Queue[Any] = queue.Queue()
    for engine in engines:
        engine_q.put(engine)

    def _execute_job(job: dict[str, Any]) -> tuple[str, int, int, dict[str, Any], float]:
        engine = engine_q.get()
        wall_started = time.perf_counter()
        try:
            result = _run_page(
                engine=engine,
                run_id=run_id,
                document_id=job["document_id"],
                filename=job["filename"],
                dpi=job["dpi"],
                source=source,
                page_number=job["page_number"],
                image_path=job["image_path"],
                image_array=job["image_array"],
            )
            wall_ms = (time.perf_counter() - wall_started) * 1000
            return job["document_id"], int(job["dpi"]), int(job["page_index"]), result, wall_ms
        except Exception as exc:
            wall_ms = (time.perf_counter() - wall_started) * 1000
            err = {"page": job["page_number"], "error": str(exc)}
            return job["document_id"], int(job["dpi"]), int(job["page_index"]), err, wall_ms
        finally:
            engine_q.put(engine)

    if jobs:
        if workers <= 1:
            outcomes = [_execute_job(job) for job in jobs]
        else:
            outcomes = []
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(_execute_job, job) for job in jobs]
                for fut in as_completed(futures):
                    outcomes.append(fut.result())
        for document_id, dpi, page_index, result, wall_ms in outcomes:
            block = next(
                meta["dpi_blocks"][dpi]
                for meta in doc_meta
                if meta["document_id"] == document_id
            )
            block["pages"][page_index] = result
            if "error" not in result:
                infer_ms = float(result.get("elapsed_ms") or 0)
                timing["ocr_infer_ms"] = round(timing["ocr_infer_ms"] + infer_ms, 2)
                timing["save_ms"] = round(
                    timing["save_ms"] + max(0.0, wall_ms - infer_ms),
                    2,
                )
                page_infer_count += 1
                peak_rss = max(peak_rss, int(result.get("rss_after_bytes") or peak_rss))

    document_results: list[dict[str, Any]] = []
    for meta in doc_meta:
        dpi_results = []
        for dpi in dpis:
            block = meta["dpi_blocks"][int(dpi)]
            pages = [page for page in block["pages"] if page is not None]
            dpi_results.append({"dpi": dpi, "pages": pages})
        document_results.append(
            {
                "document_id": meta["document_id"],
                "filename": meta["filename"],
                "page_count": meta["page_count"],
                "dpis": dpi_results,
            }
        )

    total_ms = round((time.perf_counter() - batch_started_at) * 1000, 2)
    timing["total_ms"] = total_ms
    timing["pages"] = page_infer_count
    timing["avg_infer_ms"] = (
        round(timing["ocr_infer_ms"] / page_infer_count, 2) if page_infer_count else 0.0
    )
    print(
        "[ocr] batch "
        f"docs={len(documents)} pages={page_infer_count} device={timing['device']} "
        f"workers={workers} max_side={max_side} total_ms={total_ms} "
        f"render_ms={timing['render_ms']} infer_ms={timing['ocr_infer_ms']} "
        f"avg_infer_ms={timing['avg_infer_ms']} init_ms={timing['engine_init_ms']}",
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
    ensure_directory(run_directory)
    manifest_path = run_directory / "manifest.json"
    temporary_path = manifest_path.with_suffix(".json.tmp")
    temporary_path.write_text(
        json.dumps(summary, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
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
    ensure_directory(edit_path.parent)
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