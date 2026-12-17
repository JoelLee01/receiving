from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from copy import deepcopy
from numbers import Real
from typing import Any


# Adjacent-gap threshold (vs previous item). Tighter than a whole-band span so
# neighboring print lines do not merge into one product row.
_MAX_ADJACENT_CENTER_GAP_FACTOR = 0.62
# Safety: never keep a band whose vertical center span exceeds this.
_MAX_BAND_CENTER_SPAN_FACTOR = 0.95


def structure_ocr_rows(page_data: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Group OCR detections into conservative visual-band candidates.

    One printed janggi line should become one band. Adjacent print lines are
    split by vertical center gaps even when boxes nearly touch.

    This does not classify bands as product rows or infer fields. Every result
    remains review-required until row semantics and column relationships are
    verified by a later stage.
    """
    items = page_data.get("items")
    if not isinstance(items, list):
        raise ValueError("OCR page data must contain an items list.")

    page_number = page_data.get("page", 1)
    if isinstance(page_number, bool) or not isinstance(page_number, int) or page_number < 1:
        raise ValueError("OCR page number must be a positive integer.")

    parsed_items: list[dict[str, Any]] = []
    seen_item_ids: set[int] = set()
    valid_heights: list[float] = []

    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError("Each OCR item must be an object.")
        item_id = item.get("item_id")
        if isinstance(item_id, bool) or not isinstance(item_id, int):
            raise ValueError("Each OCR item must have an integer item_id.")
        if item_id in seen_item_ids:
            raise ValueError(f"Duplicate OCR item_id: {item_id}")
        seen_item_ids.add(item_id)

        text = item.get("text")
        if not isinstance(text, str):
            raise ValueError(f"OCR item {item_id} must have text as a string.")

        bbox = _read_bbox(item.get("bbox"))
        parsed_item = {
            "item_id": item_id,
            "text": text,
            "confidence": deepcopy(item.get("confidence")),
            "bbox": bbox,
            "polygon": deepcopy(item.get("polygon", [])),
            "valid_bbox": bbox is not None,
        }
        if bbox is not None:
            valid_heights.append(bbox[3] - bbox[1])
        parsed_items.append(parsed_item)

    if not parsed_items:
        return []

    median_height = statistics.median(valid_heights) if valid_heights else 0.0
    adjacent_gap = median_height * _MAX_ADJACENT_CENTER_GAP_FACTOR
    max_center_span = median_height * _MAX_BAND_CENTER_SPAN_FACTOR
    valid_items = [item for item in parsed_items if item["valid_bbox"]]
    invalid_items = [item for item in parsed_items if not item["valid_bbox"]]

    valid_items.sort(
        key=lambda item: (
            (item["bbox"][1] + item["bbox"][3]) / 2,
            item["bbox"][0],
            item["item_id"],
        )
    )

    bands: list[list[dict[str, Any]]] = []
    current_band: list[dict[str, Any]] = []
    previous_center = 0.0

    for item in valid_items:
        center_y = (item["bbox"][1] + item["bbox"][3]) / 2
        if not current_band:
            current_band = [item]
            previous_center = center_y
        elif center_y - previous_center <= adjacent_gap:
            current_band.append(item)
            previous_center = center_y
        else:
            bands.extend(_split_band_if_needed(current_band, max_center_span))
            current_band = [item]
            previous_center = center_y

    if current_band:
        bands.extend(_split_band_if_needed(current_band, max_center_span))
    bands.extend([[item] for item in invalid_items])
    bands.sort(key=_band_sort_key)

    source_page = {
        key: deepcopy(page_data[key])
        for key in ("run_id", "document_id", "page", "source", "dpi", "image_width", "image_height")
        if key in page_data
    }
    run_id = str(page_data.get("run_id", "run"))
    document_id = str(page_data.get("document_id", "document"))
    return [
        _build_candidate(
            band,
            page_number,
            index,
            max_center_span,
            source_page,
            run_id,
            document_id,
        )
        for index, band in enumerate(bands, start=1)
    ]


def _read_bbox(value: Any) -> list[float] | None:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != 4:
        return None
    if any(isinstance(coordinate, bool) or not isinstance(coordinate, Real) for coordinate in value):
        return None

    bbox = [float(coordinate) for coordinate in value]
    if not all(math.isfinite(coordinate) for coordinate in bbox):
        return None
    x1, y1, x2, y2 = bbox
    if x2 <= x1 or y2 <= y1:
        return None
    return bbox


def _split_band_if_needed(
    band: list[dict[str, Any]],
    max_center_span: float,
) -> list[list[dict[str, Any]]]:
    """Split an over-tall band at the largest internal vertical gap."""
    if len(band) <= 1 or max_center_span <= 0:
        return [band]

    ordered = sorted(
        band,
        key=lambda item: (
            (item["bbox"][1] + item["bbox"][3]) / 2,
            item["bbox"][0],
            item["item_id"],
        ),
    )
    centers = [(item["bbox"][1] + item["bbox"][3]) / 2 for item in ordered]
    span = max(centers) - min(centers)
    if span <= max_center_span:
        return [band]

    best_index = 0
    best_gap = -1.0
    for index in range(len(centers) - 1):
        gap = centers[index + 1] - centers[index]
        if gap > best_gap:
            best_gap = gap
            best_index = index

    if best_gap <= 0:
        return [band]

    left = ordered[: best_index + 1]
    right = ordered[best_index + 1 :]
    parts: list[list[dict[str, Any]]] = []
    parts.extend(_split_band_if_needed(left, max_center_span))
    parts.extend(_split_band_if_needed(right, max_center_span))
    return parts


def _band_sort_key(band: list[dict[str, Any]]) -> tuple[float, float, int]:
    valid_bboxes = [item["bbox"] for item in band if item["bbox"] is not None]
    if valid_bboxes:
        top = min(bbox[1] for bbox in valid_bboxes)
        left = min(bbox[0] for bbox in valid_bboxes)
    else:
        top = math.inf
        left = math.inf
    return top, left, min(item["item_id"] for item in band)


def _build_candidate(
    band: list[dict[str, Any]],
    page_number: int,
    index: int,
    max_center_span: float,
    source_page: dict[str, Any],
    run_id: str,
    document_id: str,
) -> dict[str, Any]:
    ordered_items = sorted(
        band,
        key=lambda item: (
            item["bbox"][0] if item["bbox"] is not None else math.inf,
            item["bbox"][1] if item["bbox"] is not None else math.inf,
            item["item_id"],
        ),
    )
    valid_bboxes = [item["bbox"] for item in ordered_items if item["bbox"] is not None]
    if valid_bboxes:
        representative_bbox = [
            min(bbox[0] for bbox in valid_bboxes),
            min(bbox[1] for bbox in valid_bboxes),
            max(bbox[2] for bbox in valid_bboxes),
            max(bbox[3] for bbox in valid_bboxes),
        ]
    else:
        representative_bbox = None

    review_reasons: list[str] = []
    if any(item["bbox"] is None for item in ordered_items):
        review_reasons.append("invalid_or_missing_bbox")

    centers = [
        (item["bbox"][1] + item["bbox"][3]) / 2
        for item in ordered_items
        if item["bbox"] is not None
    ]
    if len(centers) > 1 and max(centers) - min(centers) > max_center_span * 0.8:
        review_reasons.append("wide_vertical_band_requires_review")

    raw_texts = [item["text"] for item in ordered_items]
    return {
        "row_id": (
            f"{run_id}-{document_id}-page-{page_number:04d}-band-{index:03d}"
        ),
        "source_page": deepcopy(source_page),
        "source_item_ids": [item["item_id"] for item in ordered_items],
        "raw_texts": raw_texts,
        "combined_text": " ".join(text for text in raw_texts if text),
        "bbox": representative_bbox,
        "source_coordinates": [
            {
                "item_id": item["item_id"],
                "bbox": deepcopy(item["bbox"]),
                "polygon": deepcopy(item["polygon"]),
            }
            for item in ordered_items
        ],
        "grouping_evidence": [
            "vertical_center_band" if len(ordered_items) > 1 else "single_detection_band",
            "left_to_right_order",
        ],
        "structure_status": "review_required",
        "review_reasons": review_reasons,
    }
