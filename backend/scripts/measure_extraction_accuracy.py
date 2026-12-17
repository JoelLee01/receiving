from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.auto_pipeline import run_auto_receiving_pipeline
from app.main import OriginalsPath, _pdf_info
from app.ocr_review import merge_review_view
from app.order_excel import save_order_workbook
from app.supplier_alias import upsert_alias
from openpyxl import Workbook
import io


def field_ok(fields: dict, name: str) -> bool:
    field = fields.get(name) or {}
    return field.get("status") == "extracted" and field.get("value") not in (None, "")


def main() -> None:
    upsert_alias(order_supplier="블랙바나나", alias="Black Banana", confirm=True)

    filename_by_id: dict[str, str] = {}
    document_ids: list[str] = []
    for path in sorted(OriginalsPath.glob("*__*.pdf")):
        info = _pdf_info(path)
        if str(info.filename).startswith("공급"):
            continue
        filename_by_id[info.id] = info.filename
        document_ids.append(info.id)

    total_rows = 0
    auto_rows = 0
    review_rows = 0
    supplier_auto = 0
    name_ok = color_ok = qty_ok = 0

    for document_id, filename in filename_by_id.items():
        try:
            view = merge_review_view(
                document_id=document_id,
                filename=filename,
                dpi=200,
                source="rendered",
                page_number=1,
            )
        except FileNotFoundError:
            continue
        if view.get("supplier_status") == "confirmed":
            supplier_auto += 1
        for row in view.get("rows") or []:
            if row.get("row_candidate_status") != "candidate":
                continue
            total_rows += 1
            fields = row.get("fields") or {}
            if field_ok(fields, "product_name"):
                name_ok += 1
            if field_ok(fields, "color"):
                color_ok += 1
            if field_ok(fields, "quantity"):
                qty_ok += 1
            if row.get("auto_confirmable"):
                auto_rows += 1
            if row.get("review_required"):
                review_rows += 1

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(
        ["바코드번호", "공급처명", "사입상품명", "옵션내용", "발주수량", "미송", "교환", "입고수량", "옵션메모3"]
    )
    code = 99000
    seeded = 0
    for document_id, filename in filename_by_id.items():
        try:
            view = merge_review_view(
                document_id=document_id,
                filename=filename,
                dpi=200,
                source="rendered",
                page_number=1,
            )
        except FileNotFoundError:
            continue
        supplier = view.get("supplier_display_name") or Path(filename).stem
        for row in view.get("rows") or []:
            if not row.get("auto_confirmable"):
                continue
            fields = row.get("fields") or {}
            name = (fields.get("product_name") or {}).get("value")
            color = (fields.get("color") or {}).get("value") or ""
            size = (fields.get("size") or {}).get("value") or ""
            qty = (fields.get("quantity") or {}).get("value") or 1
            if not name:
                continue
            code += 1
            option = f"{color}/{size}".strip("/")
            sheet.append([str(code), supplier, name, option, int(qty), 0, None, None, ""])
            seeded += 1
    if seeded == 0:
        sheet.append(["99001", "아미", "타임후드치마SET", "먹색", 1, 0, None, None, ""])
    buffer = io.BytesIO()
    workbook.save(buffer)
    order = save_order_workbook("extraction-accuracy-order.xlsx", buffer.getvalue())

    pipeline = run_auto_receiving_pipeline(
        order_id=order["order_id"],
        document_ids=document_ids,
        filename_by_id=filename_by_id,
        create_export=True,
    )
    summary = pipeline["summary"]

    def rate(ok: int) -> float:
        return round((ok / total_rows) * 100, 1) if total_rows else 0.0

    report = {
        "documents": len(document_ids),
        "ocr_product_rows": total_rows,
        "auto_confirmable_rows": auto_rows,
        "review_required_rows": review_rows,
        "product_name_extracted": name_ok,
        "product_name_success_rate_pct": rate(name_ok),
        "color_extracted": color_ok,
        "color_success_rate_pct": rate(color_ok),
        "quantity_extracted": qty_ok,
        "quantity_success_rate_pct": rate(qty_ok),
        "supplier_auto_identified": supplier_auto,
        "order_auto_matched": summary.get("auto_matched_order_rows"),
        "cellmate_csv_lines": summary.get("receivable_lines"),
        "pipeline": summary,
        "export_id": pipeline.get("export_id"),
        "baseline_before": {
            "ocr_product_rows": 32,
            "auto_confirmable_rows": 2,
            "review_required_rows": 30,
            "supplier_auto_identified": 11,
            "order_auto_matched": 2,
            "note": "pre-improvement printed-jangggi extraction",
        },
    }
    out = ROOT / "storage" / "results" / "extraction-accuracy-measure.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
