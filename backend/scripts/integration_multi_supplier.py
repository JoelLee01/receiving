"""Multi-supplier integration test using data/*.pdf. Does not auto-confirm review rows."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import shutil
import sys
from pathlib import Path

from openpyxl import Workbook, load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.main import OriginalsPath, _pdf_info, _store_pdf_bytes  # noqa: E402
from app.ocr_batch import run_documents_ocr, sync_document_status_from_existing  # noqa: E402
from app.ocr_review import list_review_summaries  # noqa: E402
from app.order_excel import OrderOriginalsPath, save_order_workbook  # noqa: E402
from app.order_match import match_order_to_ocr  # noqa: E402
from app.receiving_export import build_export_bundle  # noqa: E402
from app.receiving_rules import apply_receiving_rules  # noqa: E402
from app.supplier_alias import upsert_alias  # noqa: E402


DATA = ROOT.parent / "data"
REPORT = ROOT / "storage" / "results" / "integration-report.json"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ensure_all_data_pdfs_uploaded() -> dict:
    existing_names = {path.name.split("__", 1)[1]: path for path in OriginalsPath.glob("*__*.pdf")}
    uploaded: list[dict] = []
    skipped: list[str] = []
    hashes_before = {name: _sha(path) for name, path in existing_names.items()}

    for source in sorted(DATA.glob("*.pdf")):
        if source.name in existing_names:
            skipped.append(source.name)
            continue
        info = _store_pdf_bytes(source.name, source.read_bytes())
        uploaded.append({"filename": info.filename, "document_id": info.id, "pages": info.page_count})

    # Existing originals must remain byte-identical.
    for name, digest in hashes_before.items():
        path = existing_names[name]
        if _sha(path) != digest:
            raise RuntimeError(f"original mutated: {name}")

    return {"uploaded": uploaded, "skipped_existing": skipped, "total_data_pdfs": len(list(DATA.glob("*.pdf")))}


def sync_all_statuses() -> list[dict]:
    statuses = []
    for path in sorted(OriginalsPath.glob("*__*.pdf")):
        info = _pdf_info(path)
        statuses.append(
            sync_document_status_from_existing(
                document_id=info.id,
                filename=info.filename,
                dpi=200,
                source="rendered",
            )
        )
    return statuses


def run_pending_ocr(statuses: list[dict]) -> dict:
    pending_ids = {
        item["document_id"]
        for item in statuses
        if item.get("status") in {"pending", "failed"}
        and not str(item.get("filename", "")).startswith("공급")
    }
    documents: list[tuple[str, str, Path]] = []
    for path in sorted(OriginalsPath.glob("*__*.pdf")):
        info = _pdf_info(path)
        if info.id not in pending_ids:
            # Also include newly uploaded files that may not yet have status rows.
            if info.id in {item["document_id"] for item in statuses}:
                continue
            if str(info.filename).startswith("공급"):
                continue
        if str(info.filename).startswith("공급"):
            continue
        # Only OCR pending/failed or brand-new uploads.
        status = next((item for item in statuses if item["document_id"] == info.id), None)
        if status is None or status.get("status") in {"pending", "failed"}:
            documents.append((info.id, info.filename, path))

    if not documents:
        return {"ran": False, "document_ids": [], "summary": {"total": 0, "success": 0, "failed": 0, "skipped": 0}}

    result = run_documents_ocr(
        documents=documents,
        dpi=200,
        source="rendered",
        force=False,
        only_failed=False,
    )
    return {
        "ran": True,
        "document_ids": [item[0] for item in documents],
        "filenames": [item[1] for item in documents],
        "summary": result.get("summary"),
        "batch_id": result.get("batch_id"),
    }


def build_realistic_order(statuses: list[dict]) -> dict:
    """Order rows for real suppliers present in storage. Only known confirmed product is fully matchable."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "발주"
    sheet.append(
        [
            "바코드번호",
            "공급처명",
            "사입상품명",
            "옵션내용",
            "발주수량",
            "미송",
            "교환",
            "입고수량",
            "옵션메모3",
        ]
    )
    # Confirmed review product (Black Banana ↔ 블랙바나나 via alias).
    sheet.append(["99001", "블랙바나나", "기모뉴끔OPS", "핑크/F", 2, 0, None, None, ""])

    # One placeholder row per unique real supplier filename — no fabricated OCR confirmation.
    # These remain unmatched/review until operators confirm OCR rows.
    seen = set()
    barcode = 100000
    for item in statuses:
        filename = str(item.get("filename") or "")
        if not filename.endswith(".pdf"):
            continue
        if filename.startswith("공급"):
            continue
        supplier = Path(filename).stem
        if supplier in seen or supplier == "블랙바나나":
            continue
        seen.add(supplier)
        barcode += 1
        sheet.append([str(barcode), supplier, f"{supplier}_검수대기상품", "옵션미정", 1, 0, None, None, ""])

    buffer = io.BytesIO()
    workbook.save(buffer)
    payload = buffer.getvalue()
    info = save_order_workbook("integration-multi-supplier.xlsx", payload)
    original = OrderOriginalsPath / f"{info['order_id']}__integration-multi-supplier.xlsx"
    assert original.read_bytes() == payload
    return {"order": info, "original_path": str(original), "row_count": info["row_count"], "payload_sha": _sha(original)}


def main() -> None:
    print("== upload ==")
    upload = ensure_all_data_pdfs_uploaded()
    print(json.dumps(upload, ensure_ascii=False, indent=2))

    print("== sync status ==")
    statuses = sync_all_statuses()
    print(
        "status counts",
        {
            "total": len(statuses),
            "success": sum(i.get("status") == "success" for i in statuses),
            "failed": sum(i.get("status") == "failed" for i in statuses),
            "pending": sum(i.get("status") == "pending" for i in statuses),
        },
    )

    print("== OCR pending/failed (skip already success) ==")
    ocr = run_pending_ocr(statuses)
    print(json.dumps({k: ocr[k] for k in ("ran", "summary", "batch_id") if k in ocr}, ensure_ascii=False))
    statuses = sync_all_statuses()

    print("== alias ==")
    alias = upsert_alias(order_supplier="블랙바나나", alias="Black Banana", confirm=True)
    print(alias.get("status"), alias.get("entry", {}).get("aliases"))

    print("== order ==")
    order_info = build_realistic_order(statuses)
    print(order_info["order"]["order_id"], "rows", order_info["row_count"])

    filename_by_id = {}
    document_ids = []
    for path in sorted(OriginalsPath.glob("*__*.pdf")):
        info = _pdf_info(path)
        if str(info.filename).startswith("공급"):
            continue
        filename_by_id[info.id] = info.filename
        document_ids.append(info.id)

    print("== reviews (no auto-confirm) ==")
    reviews = list_review_summaries(filename_by_id=filename_by_id, dpi=200, source="rendered")
    review_summary = {
        "documents": len(reviews),
        "confirmed_rows": sum(item.get("confirmed_row_count") or 0 for item in reviews),
        "pending_rows": sum(item.get("pending_row_count") or 0 for item in reviews),
        "by_supplier": [
            {
                "filename": item.get("filename"),
                "supplier": item.get("supplier_display_name"),
                "supplier_status": item.get("supplier_status"),
                "confirmed": item.get("confirmed_row_count"),
                "pending": item.get("pending_row_count"),
                "ocr_status": next(
                    (s.get("status") for s in statuses if s.get("document_id") == item.get("document_id")),
                    None,
                ),
            }
            for item in reviews
        ],
    }
    print("confirmed_rows", review_summary["confirmed_rows"], "pending_rows", review_summary["pending_rows"])

    print("== match ==")
    match = match_order_to_ocr(
        order_id=order_info["order"]["order_id"],
        document_ids=document_ids,
        filename_by_id=filename_by_id,
    )
    print(json.dumps(match["summary"], ensure_ascii=False))

    print("== receiving ==")
    receiving = apply_receiving_rules(match["match_run_id"])
    print(json.dumps(receiving["summary"], ensure_ascii=False))

    print("== export ==")
    export = build_export_bundle(
        receiving["receiving_run_id"],
        pdf_total=sum(1 for s in statuses if not str(s.get("filename", "")).startswith("공급")),
        ocr_success=sum(
            1
            for s in statuses
            if s.get("status") == "success" and not str(s.get("filename", "")).startswith("공급")
        ),
        ocr_failed=sum(
            1
            for s in statuses
            if s.get("status") == "failed" and not str(s.get("filename", "")).startswith("공급")
        ),
    )
    export_dir = Path(export["paths"]["dir"])
    csv_path = export_dir / "입고엑셀.csv"
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    headers = list(rows[0].keys()) if rows else []
    assert headers == ["바코드번호", "입고수량"] or rows == []

    # Unconfirmed must not appear as receivable.
    uncertain_in_csv = [
        line
        for line in receiving["lines"]
        if line.get("include_in_receiving_csv") and line.get("review_required")
    ]
    files_ok = {
        name: (export_dir / name).is_file() and (export_dir / name).stat().st_size > 0
        for name in [
            "입고엑셀.csv",
            "완료엑셀.xlsx",
            "교환차감리스트.csv",
            "미송확인필요거래처.csv",
            "처리결과요약.json",
        ]
    }

    report = {
        "upload": upload,
        "ocr": ocr,
        "status_after": {
            "total": len(statuses),
            "success": sum(i.get("status") == "success" for i in statuses),
            "failed": sum(i.get("status") == "failed" for i in statuses),
            "pending": sum(i.get("status") == "pending" for i in statuses),
            "documents": [
                {
                    "filename": i.get("filename"),
                    "status": i.get("status"),
                    "item_count": i.get("item_count"),
                    "error": i.get("error"),
                }
                for i in statuses
                if not str(i.get("filename", "")).startswith("공급")
            ],
        },
        "reviews": review_summary,
        "match_summary": match["summary"],
        "receiving_summary": receiving["summary"],
        "export_id": export["export_id"],
        "files_ok": files_ok,
        "cellmate_csv": {"headers": headers, "rows": rows},
        "uncertain_blocked_from_csv": len(uncertain_in_csv) == 0,
        "original_order_preserved": _sha(Path(order_info["original_path"])) == order_info["payload_sha"],
        "notes": [
            "미확정 OCR 행은 자동 확정하지 않음",
            "확정 검수가 있는 블랙바나나 1행만 자동 입고 CSV 대상 가능",
            "나머지 발주 행은 검수 대기/미매칭으로 입고 CSV 제외",
        ],
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REPORT", REPORT)
    print(json.dumps({
        "files_ok": files_ok,
        "cellmate": report["cellmate_csv"],
        "uncertain_blocked": report["uncertain_blocked_from_csv"],
        "match": match["summary"],
        "receiving": receiving["summary"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
