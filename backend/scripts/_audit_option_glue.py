"""Audit OCR raw texts for name/color/size separator glue issues."""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from app.ocr_review import merge_review_view

STATUS_DIR = Path(__file__).resolve().parents[1] / "storage" / "results" / "ocr-status"
COLORS = (
    "다크브라운|다크베이지|연베이지|연핑크|카키베이지|블랙크림|"
    "블랙|화이트|베이지|핑크|네이비|그레이|브라운|아이보리|크림|"
    "블루|레드|그린|카키|오트밀|차콜|모카|라벤더|소라|검정"
)
COLOR_RE = re.compile(COLORS)
SIZE_RE = re.compile(r"(FREE|ONE\s*SIZE|OS|F|XS|S|M|L|XL|[2-9]XL|44|55|66|77|88)$", re.I)


def main() -> None:
    rows_out = []
    weird = []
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
            fields = row.get("fields") or {}
            name = (fields.get("product_name") or {}).get("value")
            color = (fields.get("color") or {}).get("value")
            size = (fields.get("size") or {}).get("value")
            raw = row.get("raw_texts") or []
            rows_out.append((view.get("supplier_display_name"), name, color, size, raw))
            texts = " | ".join(raw)
            if "／" in texts:
                weird.append(("fullwidth_slash", view.get("supplier_display_name"), name, color, size, raw))
            if name and COLOR_RE.search(str(name)):
                weird.append(("color_in_name", view.get("supplier_display_name"), name, color, size, raw))
            if color and SIZE_RE.search(str(color).replace(" ", "")) and not size:
                weird.append(("size_in_color", view.get("supplier_display_name"), name, color, size, raw))
            for text in raw:
                normalized = text.replace("／", "/")
                compact = normalized.replace(" ", "")
                # nameCOLOR without slash: 상품명블랙
                match = re.search(
                    rf"([가-힣A-Za-z0-9)\]]+)({COLORS})(/?)",
                    compact,
                )
                if match and match.group(3) != "/":
                    # color may be followed by size glued
                    rest = compact[match.end(2) :]
                    if rest == "" or SIZE_RE.match(rest) or rest.startswith("("):
                        weird.append(
                            (
                                "glued_name_color",
                                view.get("supplier_display_name"),
                                name,
                                color,
                                size,
                                raw,
                            )
                        )
                # 상품명블랙/F — slash after glued color
                if re.search(rf"[가-힣A-Za-z0-9)\]]({COLORS})/", compact):
                    weird.append(
                        (
                            "glued_then_slash_size",
                            view.get("supplier_display_name"),
                            name,
                            color,
                            size,
                            raw,
                        )
                    )
                # 블랙F
                if re.search(rf"({COLORS})(FREE|F|XS|S|M|L|XL|[2-9]XL)", compact, re.I):
                    if "/" not in normalized:
                        weird.append(
                            (
                                "glued_color_size",
                                view.get("supplier_display_name"),
                                name,
                                color,
                                size,
                                raw,
                            )
                        )

    print("total candidates", len(rows_out))
    print("weird", len(weird), Counter(item[0] for item in weird))
    for item in weird[:60]:
        print(item[0], item[1], "name=", item[2], "color=", item[3], "size=", item[4])
        print("  raw=", item[5])

    # dump sample of all raw product lines for manual review
    print("\n=== sample raw lines ===")
    for supplier, name, color, size, raw in rows_out[:30]:
        print(supplier, raw, "=>", name, color, size)


if __name__ == "__main__":
    main()
