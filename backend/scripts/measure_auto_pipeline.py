from __future__ import annotations

import io
import json
import sys
from pathlib import Path

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.auto_pipeline import run_auto_receiving_pipeline
from app.main import OriginalsPath, _pdf_info
from app.ocr_review import merge_review_view
from app.order_excel import save_order_workbook
from app.supplier_alias import upsert_alias


def main() -> None:
    upsert_alias(order_supplier="블랙바나나", alias="Black Banana", confirm=True)

    filename_by_id = {}
    document_ids = []
    for path in sorted(OriginalsPath.glob("*__*.pdf")):
        info = _pdf_info(path)
        if str(info.filename).startswith("공급"):
            continue
        filename_by_id[info.id] = info.filename
        document_ids.append(info.id)

    # Aggregate OCR auto stats without re-running OCR.
    total_rows = 0
    auto_rows = 0
    review_rows = 0
    supplier_auto = 0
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
            if row.get("auto_confirmable"):
                auto_rows += 1
            if row.get("review_required"):
                review_rows += 1

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(
        ["바코드번호", "공급처명", "사입상품명", "옵션내용", "발주수량", "미송", "교환", "입고수량", "옵션메모3"]
    )
    # Seed order rows from currently auto-confirmable OCR products.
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
            if not name:
                continue
            code += 1
            option = f"{color}/{size}".strip("/")
            sheet.append([str(code), supplier, name, option, 2, 0, None, None, ""])
            seeded += 1
    if seeded == 0:
        sheet.append(["99001", "아미", "타임후드치마SET", "먹색", 1, 0, None, None, ""])
    # Extra unmatched placeholder rows for suppliers without auto OCR.
    for filename in sorted({Path(name).stem for name in filename_by_id.values()}):
        code += 1
        sheet.append([str(code), filename, f"{filename}_미매칭샘플", "블랙/F", 1, 0, None, None, ""])
    buffer = io.BytesIO()
    workbook.save(buffer)
    order = save_order_workbook("auto-measure-order.xlsx", buffer.getvalue())

    pipeline = run_auto_receiving_pipeline(
        order_id=order["order_id"],
        document_ids=document_ids,
        filename_by_id=filename_by_id,
        create_export=True,
    )
    summary = pipeline["summary"]
    report = {
        "documents": len(document_ids),
        "supplier_auto_identified": supplier_auto,
        "ocr_product_rows": total_rows,
        "auto_confirmable_rows": auto_rows,
        "review_required_rows": review_rows,
        "pipeline": summary,
        "export_id": pipeline.get("export_id"),
        "manual_steps_before": {
            "per_row_confirm": "required for every product",
            "supplier_confirm": "required per PDF",
            "match_calc_export_buttons": 3,
        },
        "manual_steps_after": {
            "per_row_confirm": "exceptions only",
            "supplier_confirm": "filename auto + alias",
            "match_calc": "automatic on order upload",
            "export_button": 1,
        },
    }
    out = ROOT / "storage" / "results" / "auto-pipeline-measure.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
