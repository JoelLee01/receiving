"""Upload 19 janggi PDFs + 완료1215.xlsx, OCR, match/receive, print KPIs."""

from __future__ import annotations

import json
import sys
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.auto_pipeline import run_auto_receiving_pipeline
from app.main import OriginalsPath, _pdf_info, _store_pdf_bytes
from app.ocr_batch import run_documents_ocr, sync_document_status_from_existing
from app.ocr_review import merge_review_view
from app.order_excel import save_order_workbook
from app.pdf_content_index import DuplicatePdfError

ZIP_PATH = Path(r"C:\Users\byelle\Desktop\장끼1215.zip")
ORDER_PATH = Path(r"C:\Users\byelle\Desktop\완료1215.xlsx")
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


def upload_pdfs() -> dict[str, str]:
    filename_by_id: dict[str, str] = {}
    with zipfile.ZipFile(ZIP_PATH) as zf:
        for info in zf.infolist():
            name = Path(info.filename).name
            if name not in TARGET:
                continue
            payload = zf.read(info)
            try:
                stored = _store_pdf_bytes(name, payload)
                filename_by_id[stored.id] = stored.filename
                print("upload", stored.filename, stored.id[:8])
            except DuplicatePdfError as exc:
                filename_by_id[exc.existing_id] = exc.existing_filename
                print("exists", exc.existing_filename, exc.existing_id[:8])
    # Also pick up any already-stored target PDFs.
    for path in OriginalsPath.glob("*__*.pdf"):
        info = _pdf_info(path)
        if info.filename in TARGET:
            filename_by_id[info.id] = info.filename
    return filename_by_id


def main() -> None:
    print("== upload PDFs ==")
    filename_by_id = upload_pdfs()
    print("count", len(filename_by_id))
    if len(filename_by_id) != 19:
        raise SystemExit(f"expected 19 PDFs, got {len(filename_by_id)}: {sorted(filename_by_id.values())}")

    print("== order ==")
    order = save_order_workbook(ORDER_PATH.name, ORDER_PATH.read_bytes())
    print(order["order_id"], order["filename"], "rows", order["row_count"])

    documents = []
    for path in sorted(OriginalsPath.glob("*__*.pdf")):
        info = _pdf_info(path)
        if info.filename not in TARGET:
            continue
        documents.append((info.id, info.filename, path))

    print("== OCR batch ==")
    batch = run_documents_ocr(
        documents=documents,
        dpi=200,
        source="rendered",
        force=False,
        only_failed=False,
    )
    print(json.dumps(batch.get("summary"), ensure_ascii=False))

    print("== structure funnel ==")
    total_cand = 0
    zero = []
    fields: Counter[str] = Counter()
    for doc_id, filename, _path in sorted(documents, key=lambda x: x[1]):
        sync_document_status_from_existing(
            document_id=doc_id, filename=filename, dpi=200, source="rendered"
        )
        view = merge_review_view(
            document_id=doc_id,
            filename=filename,
            dpi=200,
            source="rendered",
            page_number=1,
        )
        cands = [r for r in (view.get("rows") or []) if r.get("row_candidate_status") == "candidate"]
        total_cand += len(cands)
        name = sum(1 for r in cands if (r.get("fields") or {}).get("product_name", {}).get("value"))
        color = sum(1 for r in cands if (r.get("fields") or {}).get("color", {}).get("value"))
        size = sum(1 for r in cands if (r.get("fields") or {}).get("size", {}).get("value"))
        qty = sum(
            1 for r in cands if (r.get("fields") or {}).get("quantity", {}).get("value") is not None
        )
        auto = sum(1 for r in cands if r.get("auto_confirmable"))
        fields.update({"name": name, "color": color, "size": size, "qty": qty, "auto": auto})
        print(
            f"{filename}\tcand={len(cands)}\tname={name}\tcolor={color}\tsize={size}\tqty={qty}\tauto={auto}"
        )
        if not cands:
            zero.append(filename)

    print("TOTAL_CAND", total_cand, "ZERO", zero, "FIELDS", dict(fields))

    print("== auto pipeline ==")
    pipeline = run_auto_receiving_pipeline(
        order_id=order["order_id"],
        document_ids=[doc_id for doc_id, _, _ in documents],
        filename_by_id={doc_id: filename for doc_id, filename, _ in documents},
        create_export=True,
    )
    sm = pipeline["summary"]
    keys = [
        "janggi_product_rows",
        "janggi_usable_rows",
        "janggi_linked_to_order",
        "janggi_link_review_required",
        "janggi_unlinked",
        "pending_ocr_not_ready",
        "receivable_lines",
        "exception_review_lines",
        "order_rows",
    ]
    print({k: sm.get(k) for k in keys})
    out = ROOT / "storage" / "results" / "improve19-verify.json"
    out.write_text(
        json.dumps(
            {
                "structure_candidates": total_cand,
                "zero_candidate_files": zero,
                "field_totals": dict(fields),
                "pipeline_summary": sm,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print("wrote", out)


if __name__ == "__main__":
    main()
