"""Verify option glue repair on synthetic + live OCR rows."""
from __future__ import annotations

import json
from pathlib import Path

from app.ocr_product_parser import parse_product_row_candidate
from app.ocr_review import merge_review_view

STATUS_DIR = Path(__file__).resolve().parents[1] / "storage" / "results" / "ocr-status"


def fake(text: str) -> dict:
    return {
        "row_id": "t1",
        "is_product_row_candidate": True,
        "review_reasons": [],
        "source_item_ids": [1],
        "raw_texts": [text],
        "source_coordinates": [{"item_id": 1, "bbox": [0, 0, 10, 10], "polygon": []}],
    }


def main() -> None:
    samples = {
        "상품명/블랙/F": ("상품명", "블랙", "F"),
        "상품명블랙/F": ("상품명", "블랙", "F"),
        "상품명/블랙F": ("상품명", "블랙", "F"),
        "상품명 블랙F": ("상품명", "블랙", "F"),
        "상품명블랙F": ("상품명", "블랙", "F"),
        "상품명／블랙／F": ("상품명", "블랙", "F"),
        "타임후드치마SETY먹색": ("타임후드치마SETY", "먹색", None),
        "BS-2368XBK/F": ("BS-2368X", "블랙", "F"),
        "로에베카라집업원피스/카키베이지": ("로에베카라집업원피스", "카키베이지", None),
    }
    failed = []
    for raw, expected in samples.items():
        parsed = parse_product_row_candidate(fake(raw))
        fields = parsed["fields"]
        got = (
            fields["product_name"]["value"],
            fields["color"]["value"],
            fields["size"]["value"],
        )
        if got != expected:
            failed.append((raw, expected, got, parsed.get("option_split")))
    print("synthetic failed", len(failed), "/", len(samples))
    for item in failed:
        print(" FAIL", item)

    # Live: rows that previously had color stuck / missing separators
    improved = []
    for path in STATUS_DIR.glob("*.json"):
        st = json.loads(path.read_text(encoding="utf-8"))
        if st.get("status") != "success":
            continue
        doc = st.get("document_id") or path.stem
        view = merge_review_view(
            document_id=doc,
            filename=st.get("filename"),
            dpi=200,
            source="rendered",
            page_number=1,
        )
        for row in view.get("rows") or []:
            if row.get("row_candidate_status") != "candidate":
                continue
            split = row.get("option_split") or {}
            if not split.get("repaired"):
                continue
            fields = row.get("fields") or {}
            improved.append(
                {
                    "supplier": view.get("supplier_display_name"),
                    "raw": row.get("raw_texts"),
                    "name": (fields.get("product_name") or {}).get("value"),
                    "color": (fields.get("color") or {}).get("value"),
                    "size": (fields.get("size") or {}).get("value"),
                    "method": split.get("method"),
                    "confidence": split.get("confidence"),
                }
            )
    print("live repaired rows", len(improved))
    for item in improved[:30]:
        print(
            item["supplier"],
            item["raw"],
            "=>",
            item["name"],
            "|",
            item["color"],
            "|",
            item["size"],
            item["method"],
            item["confidence"],
        )


if __name__ == "__main__":
    main()
