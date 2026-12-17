"""Recognition-only DPI/model benchmark. Does not overwrite production OCR or change parsers."""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import psutil
import pymupdf
from PIL import Image

BackendPath = Path(__file__).resolve().parents[1]
EvalRoot = BackendPath / "storage" / "results" / "ocr-recognition-eval"
GTPath = EvalRoot / "ground_truth.json"
RenderRoot = EvalRoot / "rendered"
RunsRoot = EvalRoot / "runs"
OriginalsPath = BackendPath / "storage" / "originals"


def lev(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        cur = [i]
        for j, cb in enumerate(b, start=1):
            ins = cur[j - 1] + 1
            delete = prev[j] + 1
            sub = prev[j - 1] + (ca != cb)
            cur.append(min(ins, delete, sub))
        prev = cur
    return prev[-1]


def normalize_for_match(text: str) -> str:
    t = (text or "").strip()
    t = t.replace("／", "/").replace("※", "").replace("*", "")
    t = re.sub(r"\s+", "", t)
    return t


def cer(ref: str, hyp: str) -> float:
    if not ref:
        return 0.0 if not hyp else 1.0
    return lev(ref, hyp) / max(len(ref), 1)


def classify_error(ref: str, hyp: str) -> list[str]:
    tags: list[str] = []
    if ref == hyp:
        return ["exact"]
    rn, hn = normalize_for_match(ref), normalize_for_match(hyp)
    if rn == hn:
        return ["normalize_only"]
    if "/" in ref and "/" not in hyp and normalize_for_match(ref.replace("/", "")) == hn:
        tags.append("slash_missing")
    if " " in ref and " " not in hyp and ref.replace(" ", "") == hyp.replace(" ", ""):
        tags.append("space_missing")
    # hangul diffs
    ref_ko = "".join(ch for ch in ref if "\uac00" <= ch <= "\ud7a3")
    hyp_ko = "".join(ch for ch in hyp if "\uac00" <= ch <= "\ud7a3")
    if ref_ko != hyp_ko:
        tags.append("korean_misread")
    ref_digits = re.sub(r"\D", "", ref)
    hyp_digits = re.sub(r"\D", "", hyp)
    if ref_digits != hyp_digits and (ref_digits or hyp_digits):
        # only if line is primarily numeric/style with digits
        if re.search(r"\d", ref):
            tags.append("digit_misread")
    ref_en = "".join(ch for ch in ref if ch.isascii() and ch.isalpha())
    hyp_en = "".join(ch for ch in hyp if ch.isascii() and ch.isalpha())
    if ref_en.upper() != hyp_en.upper() and ref_en:
        tags.append("latin_style_misread")
    color_words = ("블랙", "화이트", "베이지", "브라운", "다크브라운", "크림", "검정", "흰색", "회색", "곤색", "먹색", "밤색", "카키베이지")
    for c in color_words:
        if c in ref and c not in hyp:
            tags.append("color_misread")
            break
    if len(hyp) < max(1, int(len(ref) * 0.5)):
        tags.append("small_text_fail_or_truncation")
    if not tags:
        tags.append("other_mismatch")
    return tags


def find_pdf(document_id: str, filename: str) -> Path:
    direct = list(OriginalsPath.glob(f"{document_id}__*"))
    if direct:
        return direct[0]
    by_name = list(OriginalsPath.glob(f"*__{filename}"))
    if by_name:
        return by_name[0]
    raise FileNotFoundError(f"PDF not found for {document_id} / {filename}")


def render_page(pdf_path: Path, document_id: str, dpi: int, page_number: int = 1) -> Path:
    out = RenderRoot / document_id / str(dpi) / f"page-{page_number:04d}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.is_file():
        return out
    doc = pymupdf.open(pdf_path)
    try:
        page = doc[page_number - 1]
        page.get_pixmap(dpi=dpi, alpha=False).save(out)
    finally:
        doc.close()
    return out


def parse_items(raw_result: dict[str, Any]) -> list[dict[str, Any]]:
    import math
    import numpy as np

    result_data = raw_result.get("res", raw_result)
    texts = result_data.get("rec_texts") or []
    scores = result_data.get("rec_scores") or []
    polygons = result_data.get("dt_polys")
    if polygons is None:
        polygons = result_data.get("rec_polys") or []
    items = []
    for index, text in enumerate(texts):
        polygon = []
        if index < len(polygons):
            polygon = [
                [float(p[0]), float(p[1])]
                for p in np.asarray(polygons[index]).reshape(-1, 2)
            ]
        conf = float(scores[index]) if index < len(scores) else 0.0
        items.append(
            {
                "item_id": index,
                "text": str(text),
                "confidence": conf if math.isfinite(conf) else 0.0,
                "polygon": polygon,
            }
        )
    return items


def best_hyp_for_gt(gt_text: str, accept: list[str], hyps: list[str]) -> tuple[str | None, float, float]:
    candidates = [gt_text, *(accept or [])]
    best = None
    best_cer = 1.0
    best_sim = -1.0
    for hyp in hyps:
        for ref in candidates:
            c = cer(normalize_for_match(ref), normalize_for_match(hyp))
            sim = SequenceMatcher(None, normalize_for_match(ref), normalize_for_match(hyp)).ratio()
            # prefer lower CER, then higher similarity
            if c < best_cer - 1e-9 or (abs(c - best_cer) < 1e-9 and sim > best_sim):
                best_cer = c
                best_sim = sim
                best = hyp
    return best, best_cer, best_sim


def make_engine(config: dict[str, Any]) -> Any:
    from paddleocr import PaddleOCR

    kwargs = {
        "lang": config.get("lang", "korean"),
        "device": config.get("device", "cpu"),
        "use_doc_orientation_classify": False,
        "use_doc_unwarping": False,
        "use_textline_orientation": bool(config.get("use_textline_orientation", False)),
    }
    if config.get("ocr_version"):
        kwargs["ocr_version"] = config["ocr_version"]
    if config.get("text_recognition_model_name"):
        kwargs["text_recognition_model_name"] = config["text_recognition_model_name"]
        # when explicit rec model is set, still keep det via ocr_version/lang if possible
    if config.get("text_detection_model_name"):
        kwargs["text_detection_model_name"] = config["text_detection_model_name"]
    return PaddleOCR(**kwargs)


def resolve_device() -> str:
    explicit = (os.getenv("PADDLEOCR_DEVICE") or "").strip().lower()
    if explicit in {"cpu", "gpu"}:
        return explicit
    try:
        import paddle

        if paddle.is_compiled_with_cuda() and paddle.device.cuda.device_count() > 0:
            paddle.to_tensor([1.0])
            return "gpu"
    except Exception:
        pass
    return "cpu"


def run_config(
    *,
    config_name: str,
    config: dict[str, Any],
    documents: list[dict[str, Any]],
    dpis: list[int],
) -> dict[str, Any]:
    device = resolve_device()
    config = {**config, "device": device}
    print(f"[bench] init engine {config_name} device={device}", flush=True)
    started = time.perf_counter()
    engine = make_engine(config)
    init_ms = round((time.perf_counter() - started) * 1000, 2)
    process = psutil.Process(os.getpid())
    run_id = f"eval-{config_name}-{uuid.uuid4().hex[:8]}"
    run_dir = RunsRoot / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    results: list[dict[str, Any]] = []
    for doc in documents:
        document_id = doc["document_id"]
        filename = doc["filename"]
        pdf_path = find_pdf(document_id, filename)
        gt_lines = doc.get("lines") or []
        for dpi in dpis:
            image_path = render_page(pdf_path, document_id, dpi, doc.get("page") or 1)
            with Image.open(image_path) as image:
                width, height = image.size
            rss_before = process.memory_info().rss
            t0 = time.perf_counter()
            predictions = engine.predict(str(image_path))
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            rss_after = process.memory_info().rss
            if predictions:
                raw = predictions[0].json
                if hasattr(raw, "get"):
                    raw_result = raw
                else:
                    raw_result = json.loads(json.dumps(raw, default=str))
            else:
                raw_result = {"res": {"rec_texts": [], "rec_scores": [], "dt_polys": []}}
            # ensure JSON-serializable
            raw_safe = json.loads(json.dumps(raw_result, default=str))
            items = parse_items(raw_safe if isinstance(raw_safe, dict) else {"res": {}})
            hyp_texts = [item["text"] for item in items]

            line_evals = []
            error_counter: dict[str, int] = {}
            for line in gt_lines:
                hyp, line_cer, sim = best_hyp_for_gt(
                    line["text"], list(line.get("accept") or []), hyp_texts
                )
                tags = classify_error(line["text"], hyp or "")
                for tag in tags:
                    error_counter[tag] = error_counter.get(tag, 0) + 1
                hit = line_cer <= 0.05 or sim >= 0.92
                line_evals.append(
                    {
                        "id": line.get("id"),
                        "gt": line["text"],
                        "category": line.get("category"),
                        "hyp": hyp,
                        "cer": round(line_cer, 4),
                        "similarity": round(sim, 4),
                        "hit": hit,
                        "error_tags": tags,
                    }
                )

            mean_cer = (
                round(sum(x["cer"] for x in line_evals) / len(line_evals), 4)
                if line_evals
                else None
            )
            hit_rate = (
                round(sum(1 for x in line_evals if x["hit"]) / len(line_evals), 4)
                if line_evals
                else None
            )
            payload = {
                "config_name": config_name,
                "run_id": run_id,
                "document_id": document_id,
                "filename": filename,
                "supplier": doc.get("supplier"),
                "dpi": dpi,
                "image_width": width,
                "image_height": height,
                "elapsed_ms": elapsed_ms,
                "rss_before_bytes": rss_before,
                "rss_after_bytes": rss_after,
                "rss_delta_bytes": rss_after - rss_before,
                "det_count": len(items),
                "rec_count": sum(1 for item in items if str(item.get("text") or "").strip()),
                "mean_cer": mean_cer,
                "hit_rate": hit_rate,
                "error_tag_counts": error_counter,
                "line_evals": line_evals,
                "items": items,
            }
            out_path = run_dir / f"{document_id}__dpi{dpi}.json"
            out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            results.append(payload)
            print(
                f"[bench] {config_name} {filename} dpi={dpi} det={len(items)} "
                f"cer={mean_cer} hit={hit_rate} ms={elapsed_ms}",
                flush=True,
            )

    summary = summarize(config_name, config, init_ms, results)
    (run_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


def summarize(
    config_name: str,
    config: dict[str, Any],
    init_ms: float,
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    by_dpi: dict[str, list[dict[str, Any]]] = {}
    for row in results:
        by_dpi.setdefault(str(row["dpi"]), []).append(row)
    dpi_stats = {}
    for dpi, rows in by_dpi.items():
        line_cers = [line["cer"] for row in rows for line in row["line_evals"]]
        hits = [line["hit"] for row in rows for line in row["line_evals"]]
        tag_counts: dict[str, int] = {}
        for row in rows:
            for tag, count in (row.get("error_tag_counts") or {}).items():
                tag_counts[tag] = tag_counts.get(tag, 0) + count
        dpi_stats[dpi] = {
            "pages": len(rows),
            "mean_cer": round(sum(line_cers) / len(line_cers), 4) if line_cers else None,
            "hit_rate": round(sum(1 for h in hits if h) / len(hits), 4) if hits else None,
            "mean_det_count": round(sum(r["det_count"] for r in rows) / len(rows), 2),
            "mean_rec_count": round(sum(r["rec_count"] for r in rows) / len(rows), 2),
            "mean_elapsed_ms": round(sum(r["elapsed_ms"] for r in rows) / len(rows), 2),
            "mean_rss_delta_mb": round(
                sum(r["rss_delta_bytes"] for r in rows) / len(rows) / (1024 * 1024), 2
            ),
            "error_tag_counts": tag_counts,
        }
    return {
        "config_name": config_name,
        "config": config,
        "engine_init_ms": init_ms,
        "pages": len(results),
        "dpi_stats": dpi_stats,
    }


def inspect_models() -> dict[str, Any]:
    from paddleocr import PaddleOCR
    import inspect

    device = resolve_device()
    mapping = {}
    src = inspect.getsource(PaddleOCR._get_ocr_model_names)
    # Probe resolved names via temporary instances is heavy; document known mapping.
    mapping["installed_paddleocr"] = __import__("paddleocr").__version__
    mapping["device"] = device
    mapping["production_settings"] = {
        "ocr_version": "PP-OCRv5",
        "lang": "korean",
        "implies_det": "PP-OCRv5_server_det",
        "implies_rec": "korean_PP-OCRv5_mobile_rec",
        "source": "app/ocr.py + paddleocr _get_ocr_model_names",
    }
    mapping["official_korean_rec"] = {
        "name": "korean_PP-OCRv5_mobile_rec",
        "reported_accuracy": "88.0% (Baidu Korean set)",
        "scripts": ["Korean", "English", "digits"],
        "note": "PP-OCRv6 unified medium does not include Korean; lang=korean stays on PP-OCRv5 rec.",
    }
    mapping["probe_source_has_v4"] = "PP-OCRv4" in src
    mapping["probe_source_has_v5_korean"] = "korean" in src and "PP-OCRv5" in src
    return mapping


def main() -> None:
    EvalRoot.mkdir(parents=True, exist_ok=True)
    RunsRoot.mkdir(parents=True, exist_ok=True)
    gt = json.loads(GTPath.read_text(encoding="utf-8"))
    documents = gt["documents"]
    model_info = inspect_models()
    (EvalRoot / "model_inventory.json").write_text(
        json.dumps(model_info, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    configs = [
        (
            "prod_ppocrv5_korean",
            {
                "lang": "korean",
                "ocr_version": "PP-OCRv5",
                "use_textline_orientation": False,
                "label": "Production-equivalent",
            },
        ),
        (
            "ppocrv5_korean_textline_orient",
            {
                "lang": "korean",
                "ocr_version": "PP-OCRv5",
                "use_textline_orientation": True,
                "label": "Same models + textline orientation",
            },
        ),
    ]

    summaries = []
    # Full DPI sweep only for production-equivalent config.
    summaries.append(
        run_config(
            config_name="prod_ppocrv5_korean",
            config=configs[0][1],
            documents=documents,
            dpis=[200, 300, 400],
        )
    )
    # Orientation variant at 200/300 only to limit runtime.
    summaries.append(
        run_config(
            config_name="ppocrv5_korean_textline_orient",
            config=configs[1][1],
            documents=documents,
            dpis=[200, 300],
        )
    )

    # Recommend best DPI on production config without changing ops settings.
    prod = summaries[0]
    ranked = sorted(
        (
            (dpi, stats)
            for dpi, stats in (prod.get("dpi_stats") or {}).items()
            if stats.get("mean_cer") is not None
        ),
        key=lambda item: (item[1]["mean_cer"], -item[1]["hit_rate"], item[1]["mean_elapsed_ms"]),
    )
    recommendation = {
        "keep_production_config": True,
        "production": {
            "ocr_version": "PP-OCRv5",
            "lang": "korean",
            "dpi": 200,
            "rec_model": "korean_PP-OCRv5_mobile_rec",
        },
        "best_in_this_benchmark": {
            "config": "prod_ppocrv5_korean",
            "dpi": int(ranked[0][0]) if ranked else None,
            "stats": ranked[0][1] if ranked else None,
        },
        "notes": [
            "Do not change production settings without separate approval.",
            "Benchmark writes only under storage/results/ocr-recognition-eval.",
        ],
    }

    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "model_inventory": model_info,
        "ground_truth_path": str(GTPath),
        "documents": [
            {
                "supplier": d["supplier"],
                "filename": d["filename"],
                "document_id": d["document_id"],
                "line_count": len(d.get("lines") or []),
            }
            for d in documents
        ],
        "summaries": summaries,
        "recommendation": recommendation,
    }
    stamp = time.strftime("%Y%m%d-%H%M%S")
    json_path = EvalRoot / f"recognition-benchmark-{stamp}.json"
    md_path = EvalRoot / f"recognition-benchmark-{stamp}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# OCR Recognition benchmark", ""]
    md.append(f"- generated_at: `{report['generated_at']}`")
    md.append(f"- device: `{model_info.get('device')}`")
    md.append(
        f"- production model: `{model_info['production_settings']['implies_rec']}` "
        f"/ det `{model_info['production_settings']['implies_det']}`"
    )
    md.append("")
    md.append("## DPI comparison (production-equivalent PP-OCRv5 korean)")
    md.append("")
    for dpi, stats in (prod.get("dpi_stats") or {}).items():
        md.append(
            f"- **dpi {dpi}**: CER={stats['mean_cer']}, hit={stats['hit_rate']}, "
            f"det={stats['mean_det_count']}, rec={stats['mean_rec_count']}, "
            f"ms={stats['mean_elapsed_ms']}, rssΔMB={stats['mean_rss_delta_mb']}"
        )
        md.append(f"  - errors: {stats.get('error_tag_counts')}")
    md.append("")
    md.append("## Recommendation")
    md.append("")
    md.append(f"- keep production settings: **yes**")
    md.append(
        f"- best benchmark DPI under current model: **{recommendation['best_in_this_benchmark']['dpi']}**"
    )
    md.append(f"- stats: `{recommendation['best_in_this_benchmark']['stats']}`")
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(json.dumps(report["recommendation"], ensure_ascii=False, indent=2))
    print(f"REPORT_JSON={json_path}")
    print(f"REPORT_MD={md_path}")


if __name__ == "__main__":
    main()
