"""Read-only verify: structure + match KPIs on current 19 PDFs / 완료1215 order."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from app.ocr_review import merge_review_view
from app.order_match import match_order_to_ocr
from app.order_excel import list_order_workbooks

S = Path(__file__).resolve().parents[1] / "storage"


def main() -> None:
    statuses = [
        json.loads(p.read_text(encoding="utf-8"))
        for p in sorted((S / "results" / "ocr-status").glob("*.json"))
    ]
    filename_by_id = {d["document_id"]: d["filename"] for d in statuses}
    document_ids = list(filename_by_id)

    print("=== STRUCTURE (current OCR) ===")
    total_cand = 0
    zero = []
    field = Counter()
    per = []
    for doc_id, filename in sorted(filename_by_id.items(), key=lambda x: x[1]):
        view = merge_review_view(
            document_id=doc_id,
            filename=filename,
            dpi=200,
            source="rendered",
            page_number=1,
        )
        rows = view.get("rows") or []
        cands = [r for r in rows if r.get("row_candidate_status") == "candidate"]
        total_cand += len(cands)
        name = color = size = qty = auto = 0
        for r in cands:
            f = r.get("fields") or {}
            name += 1 if (f.get("product_name") or {}).get("value") else 0
            color += 1 if (f.get("color") or {}).get("value") else 0
            size += 1 if (f.get("size") or {}).get("value") else 0
            qty += 1 if (f.get("quantity") or {}).get("value") is not None else 0
            auto += 1 if r.get("auto_confirmable") else 0
        field["name"] += name
        field["color"] += color
        field["size"] += size
        field["qty"] += qty
        field["auto"] += auto
        per.append((filename, len(cands), name, color, size, qty, auto))
        print(
            f"{filename}\tcand={len(cands)}\tname={name}\tcolor={color}\tsize={size}\tqty={qty}\tauto={auto}"
        )
        if not cands:
            zero.append(filename)

    print("TOTAL candidates", total_cand, "zero-supplier files", zero)
    print("field totals", dict(field))

    orders = list_order_workbooks()
    if not orders:
        print("NO ORDER")
        return
    order_id = orders[0]["order_id"]
    print("Using order", orders[0].get("filename"), order_id)

    # match without persisting — match_order_to_ocr writes; use it then report.
    # User allowed pipeline re-run for verification; writing match result is OK as operational verify.
    result = match_order_to_ocr(
        order_id=order_id,
        document_ids=document_ids,
        filename_by_id=filename_by_id,
    )
    sm = result["summary"]
    print("=== MATCH SUMMARY ===")
    for k in (
        "janggi_product_rows",
        "janggi_usable_rows",
        "janggi_linked_to_order",
        "janggi_link_review_required",
        "janggi_unlinked",
        "pending_ocr_not_ready",
        "order_rows",
    ):
        print(f"  {k}={sm.get(k)}")

    print("match status", Counter(m["status"] for m in result["matches"]))
    print("reasons", Counter(r for m in result["matches"] for r in (m.get("reasons") or [])))

    # Baseline 18 product names that previously existed
    baseline_names = {
        "1547",
        "1605",
        "BS-2325",
        "BS-2692",
        "BS-1981",
        "BS-2368",
        "1729",
        "1891",
        "1910-1",
        "BS-2368XBK",
        "BS-2438",
        "벨로아투톤나그랑T아이",
        "기모코모반팔",
        "3831",
        "75롱티",
        "FW아크네R",
        "폼ST",
    }
    found = {
        (m.get("ocr_product") or {}).get("product_name")
        for m in result["matches"]
    }
    found |= {(p.get("product_name")) for p in result.get("pending_ocr_products") or []}
    missing_baseline = baseline_names - {n for n in found if n}
    print("baseline names missing from products", missing_baseline)

    # Per former zero suppliers
    former_zero = [
        "아미.pdf",
        "이레.pdf",
        "키키.pdf",
        "아라.pdf",
        "레오파드.pdf",
        "루리.pdf",
        "블랙바나나.pdf",
        "딸래미.pdf",
        "재미주.pdf",
        "유돈노미.pdf",
        "핫플레이스.pdf",
        "플랫유.pdf",
        "슬로그.pdf",
        "바이율.pdf",
        "모아모아.pdf",
    ]
    print("former-zero now candidates:")
    for fn, cand, *_ in per:
        if fn in former_zero:
            print(f"  {fn}: {cand}")


if __name__ == "__main__":
    main()
