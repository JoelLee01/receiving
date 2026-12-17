"""Read-only audit of current candidates / pending / unmatched. No deletes."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from app.main import OriginalsPath, _pdf_info
from app.ocr_review import merge_review_view
from app.order_match import (
    collect_confirmed_ocr_products,
    product_name_score,
    _split_option,
)
from app.supplier_alias import load_alias_store, suppliers_equivalent
from app.order_excel import get_order_workbook, list_order_workbooks
from app.color_aliases import color_match_key

TARGET = {
    "버튼.pdf",
    "루리.pdf",
    "핫플레이스.pdf",
    "아미.pdf",
    "재미주.pdf",
    "럭키룸.pdf",
    "키키.pdf",
    "깜장콩.pdf",
    "유돈노미.pdf",
    "모아모아.pdf",
    "블랙바나나.pdf",
    "이안.pdf",
    "아라.pdf",
    "플랫유.pdf",
    "바이율.pdf",
    "딸래미.pdf",
    "이레.pdf",
    "슬로그.pdf",
    "레오파드.pdf",
}

NOISE_HINTS = (
    "tel",
    "mobile",
    "전화",
    "핸드폰",
    "은행",
    "결제",
    "접수",
    "거래처",
    "공급처",
    "귀하",
    "청평화",
    "카카오",
    "부가세",
    "소계",
    "합계",
    "total",
    "vat",
    "잔:",
    "청구",
    "출고",
    "판매 1품",
    "화물",
    "택배",
    "컬러교환",
    "반품불가",
    "예금",
    "입금",
    "notice",
)


def _is_noise(text: str, name: str | None) -> str | None:
    t = (text or "").casefold()
    n = (name or "").casefold()
    blob = f"{t} {n}"
    for h in NOISE_HINTS:
        if h in blob:
            return f"noise:{h}"
    if re.search(r"\d{4}[-./]\d{1,2}[-./]\d{1,2}", text or "") and re.search(
        r"\d{1,2}:\d{2}", text or ""
    ):
        return "noise:datetime"
    if re.fullmatch(r"[\d,\.\s\-√✓✔pP]+", (text or "").strip() or "x"):
        return "noise:amount_only"
    if name and re.fullmatch(r"[\d\-./:\s()월화수목금토일]+", name):
        return "noise:date_as_name"
    if name and len(re.sub(r"[\d\s\-./:()]", "", name)) < 2 and "/" not in (text or ""):
        return "noise:thin_name"
    return None


def _field(row, key):
    f = (row.get("fields") or {}).get(key) or {}
    return f.get("value"), f.get("status")


def main() -> None:
    docs = []
    for path in sorted(OriginalsPath.glob("*__*.pdf")):
        info = _pdf_info(path)
        if info.filename in TARGET:
            docs.append((info.id, info.filename))

    all_cands = []
    by_sup: dict[str, list] = defaultdict(list)

    for doc_id, filename in docs:
        view = merge_review_view(
            document_id=doc_id,
            filename=filename,
            dpi=200,
            source="rendered",
            page_number=1,
        )
        supplier = view.get("supplier_display_name")
        for row in view.get("rows") or []:
            if row.get("row_candidate_status") != "candidate":
                continue
            name, name_st = _field(row, "product_name")
            color, color_st = _field(row, "color")
            size, size_st = _field(row, "size")
            qty, qty_st = _field(row, "quantity")
            text = row.get("combined_text") or ""
            noise = _is_noise(text, str(name) if name is not None else None)
            linked = bool(row.get("linked_band_row_ids"))
            item = {
                "document_id": doc_id,
                "filename": filename,
                "supplier": supplier,
                "row_id": row.get("row_id"),
                "text": text[:120],
                "name": name,
                "name_status": name_st,
                "color": color,
                "color_status": color_st,
                "size": size,
                "size_status": size_st,
                "qty": qty,
                "qty_status": qty_st,
                "auto": bool(row.get("auto_confirmable")),
                "review": bool(row.get("review_required")),
                "row_type": row.get("row_type"),
                "linked": linked,
                "raw_n": len(row.get("raw_texts") or []),
                "noise_tag": noise,
                "decision": row.get("decision"),
            }
            # Heuristic quality label
            if noise:
                label = "noise"
            elif not name:
                label = "incomplete_no_name"
            elif name_st != "extracted":
                label = "incomplete_name_uncertain"
            elif qty is None:
                label = "incomplete_no_qty"
            elif color is None and color_st != "extracted":
                label = "incomplete_no_color"
            else:
                label = "likely_product"
            # Split heuristic: short option-like name after another product
            if label == "likely_product" and linked is False and "/" in text:
                head = text.split("/", 1)[0].strip()
                if len(head) <= 6 and re.search(r"/[A-Za-z0-9]", text) and qty is None:
                    label = "possible_split_option"
            item["label"] = label
            all_cands.append(item)
            by_sup[str(supplier)].append(item)

    print("=== CANDIDATE LABELS ===")
    print(Counter(i["label"] for i in all_cands))
    print("total", len(all_cands))
    print("\n=== NOISE DETAIL ===")
    for i in all_cands:
        if i["label"] == "noise":
            print(f"  {i['filename']}\t{i['noise_tag']}\tname={i['name']!r}\t{i['text']!r}")

    print("\n=== PER SUPPLIER ===")
    for sup, items in sorted(by_sup.items()):
        c = Counter(i["label"] for i in items)
        print(f"{sup}\tn={len(items)}\t{dict(c)}")

    # Match run
    match_files = sorted(
        (Path("storage/results/order-matches").glob("*.json")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    m = json.loads(match_files[0].read_text(encoding="utf-8"))
    print("\n=== MATCH FILE", match_files[0].name, "===")
    print(m["summary"])

    orders = list_order_workbooks()
    order = get_order_workbook(m["order_id"] if m.get("order_id") else orders[0]["order_id"])
    order_rows = order.get("rows") or []
    alias = load_alias_store()

    print("\n=== UNMATCHED 13 ===")
    um_causes = Counter()
    for item in m.get("matches") or []:
        if item.get("status") != "unmatched":
            continue
        ocr = item.get("ocr_product") or {}
        same = [
            r
            for r in order_rows
            if suppliers_equivalent(ocr.get("supplier"), r.get("supplier"), alias)
        ]
        hits = []
        for r in same:
            sc = product_name_score(ocr.get("product_name"), r.get("product_name"))
            if sc >= 0.55:
                hits.append((sc, r.get("product_name"), r.get("option")))
        hits.sort(reverse=True)
        if not same:
            cause = "supplier_not_in_order"
        elif not hits:
            cause = "no_name_in_order_or_ocr_damaged"
        elif hits[0][0] >= 0.75:
            cause = "name_ok_but_option_or_gate_failed"
        else:
            cause = "weak_name_only"
        um_causes[cause] += 1
        print(
            f"  {ocr.get('supplier')}\t{ocr.get('product_name')!r}/{ocr.get('color')}/{ocr.get('size')}\t"
            f"cause={cause}\thits={hits[:3]}"
        )
    print("unmatched causes", dict(um_causes))

    print("\n=== REVIEW 8 ===")
    for item in m.get("matches") or []:
        if item.get("status") != "review_required":
            continue
        ocr = item.get("ocr_product") or {}
        cands = item.get("candidate_order_rows") or []
        print(
            f"  {ocr.get('supplier')}\t{ocr.get('product_name')!r}/{ocr.get('color')}/{ocr.get('size')}\t"
            f"reasons={item.get('reasons')}\tn_cands={len(cands)}\t"
            f"top={[ (c.get('product_name'), c.get('option')) for c in cands[:3]]}"
        )

    # Pending = not usable among collected products
    filename_by_id = {d: f for d, f in docs}
    products = collect_confirmed_ocr_products(
        document_ids=[d for d, _ in docs], filename_by_id=filename_by_id
    )
    usable = []
    pending = []
    for item in products:
        ok = (
            item.get("supplier_status") == "confirmed"
            and item.get("product_name")
            and item.get("quantity") is not None
            and item.get("row_type") in {"sale", "return", "exchange"}
            and (
                item.get("confirmed")
                or item.get("auto_confirmable")
                or item.get("auto_accepted")
                or item.get("decision") == "auto_confirmable"
            )
            and not item.get("review_required")
        )
        (usable if ok else pending).append(item)

    print("\n=== PENDING", len(pending), "===")
    p_causes = Counter()
    for item in pending:
        reasons = []
        if not item.get("product_name"):
            reasons.append("no_name")
        if item.get("quantity") is None:
            reasons.append("no_qty")
        if not item.get("color"):
            reasons.append("no_color")
        if item.get("review_required"):
            reasons.append("review_required")
        if not (
            item.get("auto_confirmable")
            or item.get("confirmed")
            or item.get("auto_accepted")
            or item.get("decision") == "auto_confirmable"
        ):
            reasons.append("not_auto_confirmable")
        if item.get("row_type") not in {"sale", "return", "exchange"}:
            reasons.append(f"row_type:{item.get('row_type')}")
        if item.get("supplier_status") != "confirmed":
            reasons.append("supplier_unconfirmed")
        key = "+".join(reasons) or "other"
        p_causes[key] += 1
    print("pending cause combos", p_causes.most_common(20))

    # Button regression list
    print("\n=== BUTTON CANDIDATES ===")
    for i in by_sup.get("버튼", []):
        print(
            f"  {i['label']}\t{i['name']!r}/{i['color']}/{i['size']}/q={i['qty']}\tauto={i['auto']}\t{i['text']!r}"
        )

    out = {
        "total_candidates": len(all_cands),
        "labels": dict(Counter(i["label"] for i in all_cands)),
        "candidates": all_cands,
        "pending_count": len(pending),
        "pending_causes": dict(p_causes),
        "unmatched_causes": dict(um_causes),
        "match_summary": m.get("summary"),
    }
    Path("storage/results/candidate-audit73.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("\nwrote storage/results/candidate-audit73.json")


if __name__ == "__main__":
    main()
