from __future__ import annotations

import csv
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
from app.receiving_export import resolve_export_file
from app.supplier_alias import upsert_alias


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

    total_rows = auto_rows = review_rows = 0
    for document_id, filename in filename_by_id.items():
        view = merge_review_view(
            document_id=document_id,
            filename=filename,
            dpi=200,
            source="rendered",
            page_number=1,
        )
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
    code = 88000
    for document_id, filename in filename_by_id.items():
        view = merge_review_view(
            document_id=document_id,
            filename=filename,
            dpi=200,
            source="rendered",
            page_number=1,
        )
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
            sheet.append(
                [str(code), supplier, name, f"{color}/{size}".strip("/"), int(qty), 0, None, None, ""]
            )
    buffer = io.BytesIO()
    workbook.save(buffer)
    order = save_order_workbook("receiving-cycle-order.xlsx", buffer.getvalue())

    pipeline = run_auto_receiving_pipeline(
        order_id=order["order_id"],
        document_ids=document_ids,
        filename_by_id=filename_by_id,
        create_export=True,
    )

    export_id = pipeline.get("export_id")
    csv_path = resolve_export_file(str(export_id), "receiving_csv")
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    header = rows[0] if rows else []
    body = rows[1:] if len(rows) > 1 else []

    report = {
        "cycle": [
            "existing_pdfs_reused",
            "ocr_review_merge",
            "order_excel_upload_simulated",
            "auto_match",
            "misong_exchange_calc",
            "export_bundle",
            "exception_list",
        ],
        "documents": len(document_ids),
        "ocr_product_rows": total_rows,
        "auto_confirmable_rows": auto_rows,
        "review_required_rows": review_rows,
        "order_id": order["order_id"],
        "order_filename": order.get("filename"),
        "pipeline_summary": pipeline.get("summary"),
        "csv_skipped": pipeline.get("csv_skipped"),
        "ocr_exceptions": [
            item for item in (pipeline.get("exceptions") or []) if item.get("kind") == "ocr"
        ],
        "export_id": export_id,
        "receiving_csv": {
            "path": str(csv_path.relative_to(ROOT)).replace("\\", "/"),
            "header": header,
            "row_count": len(body),
            "utf8_sig": True,
            "two_columns_ok": header == ["바코드번호", "입고수량"],
            "sample": body[:3],
        },
        "downloads": {
            "receiving_csv": f"/api/receiving/exports/{export_id}/receiving_csv",
            "complete_xlsx": f"/api/receiving/exports/{export_id}/complete_xlsx",
            "exchange_csv": f"/api/receiving/exports/{export_id}/exchange_csv",
            "misong_review_csv": f"/api/receiving/exports/{export_id}/misong_review_csv",
            "summary_json": f"/api/receiving/exports/{export_id}/summary_json",
        },
    }
    out = ROOT / "storage" / "results" / "receiving-cycle-report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
