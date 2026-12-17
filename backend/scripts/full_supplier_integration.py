"""Full-supplier integration: data/*.pdf + real order 완료1216.xlsx.

Does not re-OCR successful documents. Never mutates the source order file bytes
beyond storing a new preserved original under storage/orders/originals.
"""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.auto_pipeline import run_auto_receiving_pipeline
from app.main import OriginalsPath, _pdf_info, _store_pdf_bytes
from app.ocr_batch import run_documents_ocr, sync_document_status_from_existing
from app.ocr_review import merge_review_view
from app.order_excel import OrderOriginalsPath, save_order_workbook
from app.receiving_export import resolve_export_file
from app.supplier_alias import upsert_alias


DATA = ROOT.parent / "data"
REPORT = ROOT / "storage" / "results" / "full-supplier-integration.json"
REAL_ORDER_CANDIDATES = [
    ROOT / "storage" / "orders" / "originals" / "29d0b61a-a613-4039-8233-d02c5d22d03f__완료1216.xlsx",
    ROOT / "storage" / "orders" / "originals" / "a21cd2f1-727a-4d1e-8390-530e96c09915__완료1216.xlsx",
]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ensure_data_pdfs() -> dict:
    existing = {path.name.split("__", 1)[1]: path for path in OriginalsPath.glob("*__*.pdf")}
    before = {name: _sha(path) for name, path in existing.items()}
    uploaded = []
    skipped = []
    for source in sorted(DATA.glob("*.pdf")):
        if source.name in existing:
            skipped.append(source.name)
            continue
        info = _store_pdf_bytes(source.name, source.read_bytes())
        uploaded.append({"filename": info.filename, "document_id": info.id, "pages": info.page_count})
    for name, digest in before.items():
        if _sha(existing[name]) != digest:
            raise RuntimeError(f"original mutated: {name}")
    return {
        "data_pdf_count": len(list(DATA.glob("*.pdf"))),
        "uploaded": uploaded,
        "skipped_existing": skipped,
    }


def sync_statuses() -> list[dict]:
    statuses = []
    for path in sorted(OriginalsPath.glob("*__*.pdf")):
        info = _pdf_info(path)
        if str(info.filename).startswith("공급"):
            continue
        statuses.append(
            sync_document_status_from_existing(
                document_id=info.id,
                filename=info.filename,
                dpi=200,
                source="rendered",
            )
        )
    return statuses


def ocr_pending(statuses: list[dict]) -> dict:
    pending_ids = {
        item["document_id"]
        for item in statuses
        if item.get("status") in {"pending", "failed", None}
    }
    # Newly uploaded without status row.
    known = {item["document_id"] for item in statuses}
    documents = []
    for path in sorted(OriginalsPath.glob("*__*.pdf")):
        info = _pdf_info(path)
        if str(info.filename).startswith("공급"):
            continue
        if info.id in pending_ids or info.id not in known:
            status = next((item for item in statuses if item["document_id"] == info.id), None)
            if status is None or status.get("status") in {"pending", "failed"}:
                documents.append((info.id, info.filename, path))
    if not documents:
        return {"ran": False, "count": 0, "summary": {"success": 0, "failed": 0, "skipped": 0}}
    result = run_documents_ocr(
        documents=documents,
        dpi=200,
        source="rendered",
        force=False,
        only_failed=False,
    )
    return {
        "ran": True,
        "count": len(documents),
        "filenames": [item[1] for item in documents],
        "summary": result.get("summary"),
        "batch_id": result.get("batch_id"),
    }


def seed_aliases() -> list[dict]:
    pairs = [
        ("블랙바나나", "Black Banana"),
        ("키키", "키키샵"),
        ("엠제이룩", "엠제이"),
    ]
    results = []
    for order_name, alias in pairs:
        results.append(upsert_alias(order_supplier=order_name, alias=alias, confirm=True))
    return results


def load_real_order() -> dict:
    source = next((path for path in REAL_ORDER_CANDIDATES if path.is_file()), None)
    if source is None:
        raise FileNotFoundError("실제 발주 엑셀(완료1216.xlsx)을 찾을 수 없습니다.")
    payload = source.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    order = save_order_workbook("완료1216.xlsx", payload)
    stored = OrderOriginalsPath / f"{order['order_id']}__완료1216.xlsx"
    if _sha(stored) != digest:
        raise RuntimeError("발주 원본 저장 무결성 실패")
    # Source candidate file must remain untouched.
    if _sha(source) != digest:
        raise RuntimeError("원본 발주 파일이 변경되었습니다")
    return {"order": order, "source": str(source), "sha256": digest}


def collect_ocr_stats(document_ids: list[str], filename_by_id: dict[str, str]) -> dict:
    total = auto = review = supplier_auto = 0
    misong_rows = 0
    for document_id in document_ids:
        filename = filename_by_id[document_id]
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
            total += 1
            if row.get("auto_confirmable"):
                auto += 1
            if row.get("review_required"):
                review += 1
            blob = " ".join(str(item) for item in (row.get("raw_texts") or []))
            if "※" in blob or "미송" in blob.replace(" ", ""):
                misong_rows += 1
    return {
        "ocr_product_rows": total,
        "auto_confirmable_rows": auto,
        "exception_rows": review,
        "supplier_auto_identified": supplier_auto,
        "ocr_rows_with_misong_marker": misong_rows,
    }


def main() -> None:
    print("== upload data PDFs ==")
    upload = ensure_data_pdfs()
    print(json.dumps(upload, ensure_ascii=False))

    print("== sync ==")
    statuses = sync_statuses()
    print(
        {
            "total": len(statuses),
            "success": sum(i.get("status") == "success" for i in statuses),
            "failed": sum(i.get("status") == "failed" for i in statuses),
            "pending": sum(i.get("status") not in {"success", "failed"} for i in statuses),
        }
    )

    print("== OCR pending only ==")
    ocr = ocr_pending(statuses)
    print(json.dumps({k: ocr.get(k) for k in ("ran", "count", "summary", "filenames")}, ensure_ascii=False))
    statuses = sync_statuses()

    print("== aliases ==")
    aliases = seed_aliases()
    print([item.get("status") for item in aliases])

    print("== real order ==")
    order_info = load_real_order()
    print(order_info["order"]["order_id"], "rows", order_info["order"]["row_count"])

    filename_by_id = {}
    document_ids = []
    for path in sorted(OriginalsPath.glob("*__*.pdf")):
        info = _pdf_info(path)
        if str(info.filename).startswith("공급"):
            continue
        # Prefer data/ supplier set + already-stored related PDFs.
        filename_by_id[info.id] = info.filename
        document_ids.append(info.id)

    ocr_stats = collect_ocr_stats(document_ids, filename_by_id)
    print("== ocr stats ==")
    print(json.dumps(ocr_stats, ensure_ascii=False))

    print("== auto pipeline ==")
    pipeline = run_auto_receiving_pipeline(
        order_id=order_info["order"]["order_id"],
        document_ids=document_ids,
        filename_by_id=filename_by_id,
        create_export=True,
    )
    summary = pipeline["summary"]
    csv_skipped = pipeline.get("csv_skipped") or []
    misong_excluded = [
        item
        for item in csv_skipped
        if "misong" in str(item.get("process_status") or "")
        or any("misong" in str(reason) for reason in (item.get("reasons") or []))
    ]
    exchange_lines = [
        line
        for line in (pipeline.get("receiving") or {}).get("lines") or []
        if int(line.get("exchange_qty") or 0) != 0
        or str(line.get("process_status") or "").startswith("exchange")
        or str(line.get("row_type") or "") in {"exchange", "return"}
    ]

    export_id = pipeline.get("export_id")
    export_files = {}
    if export_id:
        for kind, label in [
            ("receiving_csv", "입고엑셀.csv"),
            ("complete_xlsx", "완료엑셀.xlsx"),
            ("exchange_csv", "교환차감리스트.csv"),
            ("misong_review_csv", "미송확인필요거래처.csv"),
            ("summary_json", "처리결과요약.json"),
        ]:
            path = resolve_export_file(str(export_id), kind)
            export_files[label] = {
                "exists": path.is_file(),
                "size": path.stat().st_size if path.is_file() else 0,
            }
        csv_path = resolve_export_file(str(export_id), "receiving_csv")
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
        cellmate = {
            "header": rows[0] if rows else [],
            "row_count": max(len(rows) - 1, 0),
            "two_columns_ok": bool(rows) and rows[0] == ["바코드번호", "입고수량"],
        }
    else:
        cellmate = {"header": [], "row_count": 0, "two_columns_ok": False}

    data_names = {path.name for path in DATA.glob("*.pdf")}
    storage_data_overlap = [
        name for name in filename_by_id.values() if name in data_names
    ]

    report = {
        "upload": upload,
        "ocr_run": ocr,
        "status_after": {
            "total": len(statuses),
            "success": sum(i.get("status") == "success" for i in statuses),
            "failed": sum(i.get("status") == "failed" for i in statuses),
            "pending": sum(i.get("status") not in {"success", "failed"} for i in statuses),
            "data_pdf_present_in_storage": len(storage_data_overlap),
            "documents": [
                {
                    "filename": i.get("filename"),
                    "status": i.get("status"),
                    "item_count": i.get("item_count"),
                    "error": i.get("error"),
                }
                for i in statuses
            ],
        },
        "ocr_stats": ocr_stats,
        "order": {
            "order_id": order_info["order"]["order_id"],
            "filename": order_info["order"]["filename"],
            "row_count": order_info["order"]["row_count"],
            "source_preserved_sha256": order_info["sha256"],
        },
        "pipeline_summary": summary,
        "metrics": {
            "pdf_total": len(document_ids),
            "data_pdf_target": upload["data_pdf_count"],
            "ocr_product_rows": ocr_stats["ocr_product_rows"],
            "auto_confirmable_rows": ocr_stats["auto_confirmable_rows"],
            "exception_rows": ocr_stats["exception_rows"],
            "supplier_auto_identified": ocr_stats["supplier_auto_identified"],
            "order_auto_matched": summary.get("auto_matched_order_rows"),
            "csv_receivable_rows": summary.get("receivable_lines"),
            "csv_skipped_matched": summary.get("csv_skipped_matched"),
            "misong_excluded_matched": len(misong_excluded),
            "exchange_or_return_lines": len(exchange_lines),
        },
        "csv_skipped": csv_skipped,
        "misong_excluded": misong_excluded,
        "ocr_exceptions": [
            item for item in (pipeline.get("exceptions") or []) if item.get("kind") == "ocr"
        ],
        "export_id": export_id,
        "export_files": export_files,
        "cellmate_csv": cellmate,
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REPORT", REPORT)
    print(json.dumps(report["metrics"], ensure_ascii=False, indent=2))
    print(json.dumps({"export_files": export_files, "cellmate": cellmate}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
