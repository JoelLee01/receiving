from __future__ import annotations

import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, Literal

import cv2
import numpy as np
import pymupdf
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field
from .ocr import (
    OCRDPI,
    OCRSource,
    delete_ocr_results_for_document,
    get_ocr_page,
    list_ocr_runs,
    resolve_ocr_device,
    run_ocr_batch,
    save_ocr_edits,
    warmup_engine,
)
from .ocr_batch import (
    OCRStatusPath,
    find_latest_successful_run,
    get_document_status,
    run_documents_ocr,
    sync_document_status_from_existing,
)
from .ocr_review import (
    batch_confirm_supplier,
    confirm_rows_for_document,
    confirm_supplier,
    list_review_summaries,
    merge_review_view,
    save_row_review,
)
from .ocr_structure import (
    get_structure_sidecar,
    list_structure_sidecars,
    save_structure_sidecar,
    structure_stored_ocr_page,
)
from .order_excel import OrderExcelError, get_order_workbook, list_order_workbooks, save_order_workbook
from .order_worksheet import (
    add_row as worksheet_add_row,
    build_worksheet_view,
    cancel_row as worksheet_cancel_row,
    exclude_ocr_product as worksheet_exclude_ocr,
    patch_cells as worksheet_patch_cells,
    undo_last as worksheet_undo_last,
)
from .auto_pipeline import (
    link_ocr_row_in_latest_pipeline,
    refresh_pipeline_work_state,
    run_auto_receiving_pipeline,
)
from .order_match import load_match_run, match_order_to_ocr, override_match
from .pdf_content_index import (
    DuplicatePdfError,
    duplicate_issue_payload,
    find_existing_by_hash,
    register_content_hash,
    sha256_bytes,
    unregister_document,
)
from .processing_history import get_latest_pipeline, list_processing_history, load_pipeline
from .learning_store import ensure_learning_store, learning_status
from .option_match_memory import suggest_order_option_candidates, upsert_option_rule
from .product_code import primary_product_code, upsert_product_code_link
from .product_name_links import upsert_product_name_link
from .session_state import load_session_state, mark_session_ended
from .test_data_reset import preview_test_reset, reset_test_data
from .vault_purge import preview_vault_purge, purge_all_vault, verify_preserved_paths
from .manual_order_qty import (
    document_manual_done,
    list_order_rows_for_supplier,
    load_manual_entries,
    save_manual_entries,
)
from .receiving_export import (
    build_export_bundle,
    build_misong_csv_bundle,
    resolve_export_download_name,
    resolve_export_file,
)
from .receiving_rules import apply_receiving_rules, load_receiving_run
from .supplier_alias import delete_alias_entry, list_aliases, upsert_alias
from .zip_ingest import ZipIngestError, extract_pdf_members
from .agent_security import (
    APP_VERSION as AGENT_APP_VERSION,
    agent_status_payload,
    bind_host,
    bind_mode,
    confirm_pairing,
    cors_allow_origin_regex,
    cors_allow_origins,
    ensure_agent_store,
    restore_session,
    revoke_pairing,
    start_pairing,
)
from .agent_middleware import AgentSecurityMiddleware
from .pair_ui import PAIR_HTML

BackendPath = Path(__file__).resolve().parents[1]
StoragePath = BackendPath / "storage"
OriginalsPath = StoragePath / "originals"
ZipUploadsPath = StoragePath / "uploads" / "zips"
RenderedPath = StoragePath / "temporary" / "rendered"
ResultsPath = StoragePath / "results" / "preprocessed"
for storage_path in (OriginalsPath, ZipUploadsPath, RenderedPath, ResultsPath):
    storage_path.mkdir(parents=True, exist_ok=True)
ensure_learning_store()
ensure_agent_store()

DPI = Literal[150, 200, 300, 400]

app = FastAPI(title="Dongdaemun Receiving API", version=AGENT_APP_VERSION)
# Inner auth first; CORS added last so it is the outermost layer (preflight).
app.add_middleware(AgentSecurityMiddleware)
_cors_kwargs: dict[str, Any] = {
    "allow_origins": cors_allow_origins(),
    "allow_credentials": False,
    "allow_methods": ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    "allow_headers": ["Content-Type", "Authorization"],
}
_cors_regex = cors_allow_origin_regex()
if _cors_regex:
    _cors_kwargs["allow_origin_regex"] = _cors_regex
app.add_middleware(CORSMiddleware, **_cors_kwargs)


@app.on_event("startup")
def _warmup_ocr_engine() -> None:
    """Load PaddleOCR once so the first batch is not paying cold-start alone."""
    try:
        info = warmup_engine()
        print(f"[startup] ocr warmup ok device={info.get('device')} init_ms={info.get('init_ms')}", flush=True)
    except Exception as exc:  # noqa: BLE001 - API should still boot without OCR warm
        print(f"[startup] ocr warmup skipped: {exc}", flush=True)


@app.get("/api/system/ocr-device")
def ocr_device_status() -> dict[str, Any]:
    device = resolve_ocr_device()
    payload: dict[str, Any] = {
        "resolved_device": device,
        "env_PADDLEOCR_DEVICE": os.getenv("PADDLEOCR_DEVICE"),
        "cuda_compiled": None,
        "cuda_device_count": None,
        "paddle_device": None,
    }
    try:
        import paddle

        payload["cuda_compiled"] = bool(paddle.is_compiled_with_cuda())
        try:
            payload["cuda_device_count"] = int(paddle.device.cuda.device_count())
        except Exception as exc:  # noqa: BLE001
            payload["cuda_device_count_error"] = str(exc)
        try:
            payload["paddle_device"] = str(paddle.get_device())
        except Exception as exc:  # noqa: BLE001
            payload["paddle_device_error"] = str(exc)
    except Exception as exc:  # noqa: BLE001
        payload["paddle_import_error"] = str(exc)
    return payload


class PdfInfo(BaseModel):
    id: str
    filename: str
    page_count: int
    size_bytes: int


class UploadIssue(BaseModel):
    filename: str
    message: str


class DuplicateUpload(BaseModel):
    filename: str
    message: str
    existing_id: str
    existing_filename: str
    content_sha256: str


class UploadBatch(BaseModel):
    files: list[PdfInfo]
    errors: list[UploadIssue]
    duplicates: list[DuplicateUpload] = Field(default_factory=list)


class VaultPurgeRequest(BaseModel):
    confirm: bool = False


class TestResetRequest(BaseModel):
    confirm: bool = False


class OptionSuggestRequest(BaseModel):
    order_id: str
    supplier: str | None = None
    product_name: str | None = None
    color: str | None = None
    size: str | None = None
    limit: int = 8
    browse_all: bool = False
    search: str | None = None
    any_supplier: bool = False
    supplier_scope: Literal["current", "all", "other"] | None = None


class OptionRuleRequest(BaseModel):
    supplier: str
    product_name: str
    kind: Literal["color", "size"]
    janggi_value: str
    order_value: str
    conflict_mode: Literal["keep", "replace"] = "keep"


class OrderUploadInfo(BaseModel):
    order_id: str
    filename: str
    size_bytes: int
    sheet_name: str
    header_row: int
    columns: dict[str, int]
    row_count: int


class OrderRow(BaseModel):
    excel_row: int
    barcode: str | None
    supplier: str | None
    product_name: str | None
    option: str | None
    order_qty: int | float | None
    missing_qty: int | float | None
    exchange_qty: int | float | None
    received_qty: int | float | None
    option_memo3: str | None


class OrderDetail(OrderUploadInfo):
    rows: list[OrderRow]


class RenderedPage(BaseModel):
    page_number: int
    url: str
    width: int
    height: int


class RenderResult(BaseModel):
    document_id: str
    dpi: DPI
    pages: list[RenderedPage]


class PreprocessOptions(BaseModel):
    grayscale: bool = False
    contrast: bool = False
    denoise: bool = False
    sharpen: bool = False
    deskew: bool = False
    binarize: bool = False


class OCRRunRequest(BaseModel):
    document_ids: list[str] = Field(min_length=1, max_length=30)
    dpis: list[OCRDPI] = Field(min_length=1)
    source: OCRSource = "rendered"


class OCRBatchRequest(BaseModel):
    document_ids: list[str] | None = Field(default=None, max_length=100)
    dpi: OCRDPI = 200
    source: OCRSource = "rendered"
    force: bool = False
    only_failed: bool = False


class OCREditItem(BaseModel):
    item_id: int
    text: str = Field(max_length=1000)


class OCREditRequest(BaseModel):
    items: list[OCREditItem]


class OCRAnalysisEvidence(BaseModel):
    item_id: int
    text: str
    bbox: list[float] | None
    polygon: list[list[float]]


class OCRParsedField(BaseModel):
    value: str | int | None
    status: Literal["extracted", "uncertain", "missing"]
    evidence: list[OCRAnalysisEvidence]
    reasons: list[str]


class OCRRowCoordinate(BaseModel):
    item_id: int
    bbox: list[float] | None
    polygon: list[list[float]]


class OCRRequiredFieldIssue(BaseModel):
    field: str
    status: str
    reason: str


class OCRProductRowAnalysis(BaseModel):
    row_id: str
    source_page: dict[str, Any]
    source_item_ids: list[int]
    raw_texts: list[str]
    combined_text: str
    bbox: list[float] | None
    source_coordinates: list[OCRRowCoordinate]
    is_product_row_candidate: bool | None
    row_candidate_status: Literal["candidate", "non_product", "uncertain"]
    field_parse_status: Literal["parsed", "skipped"]
    field_parse_skip_reason: str | None
    fields: dict[str, OCRParsedField] | None
    row_type: Literal["sale", "return", "exchange", "unknown"]
    row_type_confidence: Literal["likely", "uncertain"]
    decision: Literal["auto_confirmable", "review_required", "blocked"]
    auto_confirmable: bool
    required_field_issues: list[OCRRequiredFieldIssue]
    review_required: bool
    review_reasons: list[str]
    band_grouping: dict[str, Any]


class OCRProductAnalysisResponse(BaseModel):
    run_id: str
    document_id: str
    filename: str | None
    supplier_display_name: str | None
    supplier_status: Literal["uncertain", "confirmed"] = "uncertain"
    supplier_review_required: bool = True
    page: int
    dpi: int
    source: OCRSource
    image_width: int | None
    image_height: int | None
    total_row_count: int
    product_row_candidate_count: int
    non_product_row_count: int
    uncertain_row_count: int
    auto_confirmable_row_count: int
    review_required_row_count: int
    blocked_row_count: int
    sale_row_count: int = 0
    return_row_count: int = 0
    exchange_row_count: int = 0
    unknown_row_type_count: int = 0
    rows: list[OCRProductRowAnalysis]


class OCRStructureRequest(BaseModel):
    document_ids: list[str] | None = Field(default=None, max_length=100)
    dpi: OCRDPI = 200
    source: OCRSource = "rendered"
    page_number: int = Field(default=1, ge=1)
    save: bool = True


class ReviewSupplierRequest(BaseModel):
    supplier_name: str = Field(min_length=1, max_length=200)
    dpi: OCRDPI = 200
    source: OCRSource = "rendered"
    page_number: int = Field(default=1, ge=1)


class ReviewSupplierBatchRequest(BaseModel):
    document_ids: list[str] = Field(min_length=1, max_length=100)
    supplier_name: str = Field(min_length=1, max_length=200)
    dpi: OCRDPI = 200
    source: OCRSource = "rendered"


class ReviewRowFields(BaseModel):
    product_name: str | None = None
    color: str | None = None
    size: str | None = None
    quantity: int | str | None = None


class ReviewRowRequest(BaseModel):
    fields: ReviewRowFields
    row_type: Literal["sale", "return", "exchange", "unknown"] = "unknown"
    confirm: bool = False
    dpi: OCRDPI = 200
    source: OCRSource = "rendered"
    page_number: int = Field(default=1, ge=1)
    # Optional: persist order-option link when confirming (updates match + pipeline).
    order_excel_row: int | None = None
    pipeline_id: str | None = None
    # 깜장콩: True=빨간펜 동그라미 입고, False=동그라미 없음(미입고).
    circled_receive: bool | None = None


class ManualOrderQtyEntry(BaseModel):
    excel_row: int
    received_qty: int | None = None
    missing_qty: int | None = None
    barcode: str | None = None
    product_name: str | None = None
    option: str | None = None


class ManualOrderQtyRequest(BaseModel):
    order_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    supplier: str | None = None
    pipeline_id: str | None = None
    entries: list[ManualOrderQtyEntry] = Field(default_factory=list)


class ReviewConfirmRowsRequest(BaseModel):
    row_ids: list[str] | None = None
    dpi: OCRDPI = 200
    source: OCRSource = "rendered"
    page_number: int = Field(default=1, ge=1)


class OrderMatchRequest(BaseModel):
    order_id: str = Field(min_length=1)
    document_ids: list[str] | None = Field(default=None, max_length=200)


class MatchOverrideRequest(BaseModel):
    ocr_document_id: str | None = None
    ocr_row_id: str | None = None
    order_excel_row: int | None = None
    clear: bool = False
    disposition: Literal["non_order"] | None = None
    disposition_reason: str | None = None


class WorksheetExcludeOcrRequest(BaseModel):
    document_id: str
    row_id: str
    reason: str = Field(min_length=1)
    match_id: str | None = None
    enrich: bool = True


class ReceivingCalculateRequest(BaseModel):
    match_run_id: str = Field(min_length=1)


class ReceivingExportRequest(BaseModel):
    receiving_run_id: str = Field(min_length=1)


class MisongCsvExportRequest(BaseModel):
    keep_suppliers: list[str] = Field(default_factory=list)
    zero_suppliers: list[str] = Field(default_factory=list)
    receiving_run_id: str | None = None


class AutoPipelineRequest(BaseModel):
    order_id: str = Field(min_length=1)
    document_ids: list[str] | None = Field(default=None, max_length=200)
    create_export: bool = False


class SupplierAliasRequest(BaseModel):
    order_supplier: str = Field(min_length=1, max_length=200)
    alias: str = Field(min_length=1, max_length=200)
    confirm: bool = True


class WorksheetCellPatch(BaseModel):
    row_id: str = Field(min_length=1)
    field: str = Field(min_length=1)
    value: Any = None


class WorksheetPatchRequest(BaseModel):
    patches: list[WorksheetCellPatch] = Field(min_length=1, max_length=500)
    expected_revision: int | None = None
    enrich: bool = True


class WorksheetAddRowRequest(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    duplicate_from: str | None = None


class WorksheetCancelRequest(BaseModel):
    reason: str | None = None
    status: Literal["cancelled", "replaced"] = "cancelled"


def _safe_filename(filename: str | None) -> str:
    basename = (filename or "receipt.pdf").replace("\\", "/").split("/")[-1]
    if not basename.lower().endswith(".pdf"):
        raise ValueError("PDF 파일만 업로드할 수 있습니다.")
    basename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", basename).strip(" .")
    if not basename:
        basename = "receipt.pdf"
    stem = Path(basename).stem[:150]
    return f"{stem}.pdf"


def _safe_zip_filename(filename: str | None) -> str:
    basename = (filename or "receipts.zip").replace("\\", "/").split("/")[-1]
    if not basename.lower().endswith(".zip"):
        raise ValueError("ZIP 파일만 업로드할 수 있습니다.")
    basename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", basename).strip(" .")
    if not basename:
        basename = "receipts.zip"
    stem = Path(basename).stem[:150]
    return f"{stem}.zip"


def _store_pdf_bytes(filename: str, payload: bytes) -> PdfInfo:
    if not payload.startswith(b"%PDF-"):
        raise ValueError("유효한 PDF 파일이 아닙니다.")
    content_sha256 = sha256_bytes(payload)
    existing = find_existing_by_hash(OriginalsPath, content_sha256)
    if existing:
        existing_id, existing_filename = existing
        raise DuplicatePdfError(
            existing_id=existing_id,
            existing_filename=existing_filename,
            content_sha256=content_sha256,
        )
    document_id = str(uuid.uuid4())
    temporary_path = OriginalsPath / f".{document_id}.upload"
    try:
        temporary_path.write_bytes(payload)
        with pymupdf.open(temporary_path) as document:
            if document.page_count < 1:
                raise ValueError("페이지가 없는 PDF입니다.")
            page_count = document.page_count
        final_path = OriginalsPath / f"{document_id}__{_safe_filename(filename)}"
        temporary_path.replace(final_path)
        register_content_hash(
            OriginalsPath,
            content_sha256=content_sha256,
            document_id=document_id,
        )
        return PdfInfo(
            id=document_id,
            filename=_safe_filename(filename),
            page_count=page_count,
            size_bytes=len(payload),
        )
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise


def _document_path(document_id: str) -> Path:
    try:
        normalized_id = str(uuid.UUID(document_id))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="PDF를 찾을 수 없습니다.") from exc

    matches = list(OriginalsPath.glob(f"{normalized_id}__*.pdf"))
    if not matches:
        raise HTTPException(status_code=404, detail="PDF를 찾을 수 없습니다.")
    return matches[0]


def _pdf_info(path: Path) -> PdfInfo:
    document_id, _, filename = path.name.partition("__")
    try:
        if not path.is_file() or path.stat().st_size <= 0:
            raise ValueError("empty or missing pdf")
        with pymupdf.open(path) as document:
            page_count = document.page_count
    except Exception as exc:
        raise HTTPException(status_code=422, detail="저장된 PDF를 읽을 수 없습니다.") from exc
    return PdfInfo(
        id=document_id,
        filename=filename,
        page_count=page_count,
        size_bytes=path.stat().st_size,
    )


def _try_pdf_info(path: Path) -> PdfInfo | None:
    """Best-effort PDF metadata for list endpoints (skip corrupt/mid-delete files)."""
    try:
        return _pdf_info(path)
    except HTTPException:
        return None
    except Exception:
        return None


def _list_readable_pdfs() -> list[PdfInfo]:
    items: list[PdfInfo] = []
    for path in sorted(OriginalsPath.glob("*__*.pdf")):
        info = _try_pdf_info(path)
        if info is not None:
            items.append(info)
    return items


def _render_path(document_id: str, dpi: int, page_number: int) -> Path:
    return RenderedPath / document_id / str(dpi) / f"page-{page_number:04d}.png"


def _result_path(document_id: str, dpi: int, page_number: int) -> Path:
    return ResultsPath / document_id / str(dpi) / f"page-{page_number:04d}.png"


def _validate_dpi(dpi: int) -> None:
    if dpi not in (150, 200, 300, 400):
        raise HTTPException(status_code=422, detail="DPI는 150, 200, 300 또는 400이어야 합니다.")


def _normalize_run_id(run_id: str) -> str:
    try:
        return str(uuid.UUID(run_id))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="OCR 실행 결과를 찾을 수 없습니다.") from exc


def _validate_ocr_dpi(dpi: int) -> None:
    if dpi not in (200, 300, 400):
        raise HTTPException(status_code=422, detail="OCR DPI는 200, 300 또는 400이어야 합니다.")


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


class PairingConfirmBody(BaseModel):
    code: str = Field(min_length=4, max_length=32)


@app.get("/api/agent/status")
def agent_status() -> dict[str, Any]:
    ocr_ready: bool | None = None
    ocr_device: str | None = None
    try:
        ocr_device = resolve_ocr_device()
        # Warm cache may already be loaded from startup; treat device resolve as ready signal.
        ocr_ready = True
    except Exception:  # noqa: BLE001
        ocr_ready = False
    return agent_status_payload(ocr_ready=ocr_ready, ocr_device=ocr_device)


@app.post("/api/agent/pairing/start")
def agent_pairing_start() -> dict[str, Any]:
    """Generate a one-time pairing code on this PC (local tools / local UI only)."""
    result = start_pairing()
    if not result.get("ok"):
        raise HTTPException(
            status_code=429 if result.get("error") == "rate_limited" else 400,
            detail=result,
        )
    return result


@app.post("/api/agent/pairing/confirm")
def agent_pairing_confirm(body: PairingConfirmBody) -> dict[str, Any]:
    result = confirm_pairing(body.code)
    if not result.get("ok"):
        status = 429 if result.get("error") == "rate_limited" else 400
        raise HTTPException(status_code=status, detail=result)
    return result


@app.post("/api/agent/pairing/revoke")
def agent_pairing_revoke() -> dict[str, Any]:
    return revoke_pairing()


@app.post("/api/agent/session/restore")
def agent_session_restore(request: Request) -> dict[str, Any]:
    """Return PC-stored bearer for Vercel when already paired (Credential Manager).

    Requires Origin=operations and loopback Host. Token plaintext is never logged.
    """
    result = restore_session(
        origin=request.headers.get("origin"),
        host=request.headers.get("host"),
    )
    if not result.get("ok"):
        err = result.get("error")
        if err == "rate_limited":
            raise HTTPException(status_code=429, detail=result)
        if err == "forbidden":
            raise HTTPException(status_code=403, detail=result)
        raise HTTPException(status_code=401, detail=result)
    return result


@app.get("/agent/pair", response_class=HTMLResponse)
def agent_pair_page() -> HTMLResponse:
    """Desktop shortcut target: show pairing code without using a terminal."""
    return HTMLResponse(content=PAIR_HTML)


@app.post("/api/orders", response_model=OrderUploadInfo)
async def upload_order_excel(file: UploadFile = File(...)) -> OrderUploadInfo:
    """Store an order workbook without modifying the caller-provided original bytes path.

    The uploaded bytes are saved under storage/orders/originals and never overwritten
    in place. Later receiving exports must write separate copy files only.
    """
    try:
        payload = await file.read()
        info = save_order_workbook(file.filename or "order.xlsx", payload)
        return OrderUploadInfo(**info)
    except OrderExcelError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail="발주 엑셀을 저장하지 못했습니다.") from exc
    finally:
        await file.close()


@app.get("/api/orders", response_model=list[OrderUploadInfo])
def list_orders() -> list[OrderUploadInfo]:
    return [OrderUploadInfo(**item) for item in list_order_workbooks()]


@app.get("/api/orders/{order_id}", response_model=OrderDetail)
def read_order(order_id: str) -> OrderDetail:
    try:
        data = get_order_workbook(order_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="발주 엑셀을 찾을 수 없습니다.") from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return OrderDetail(**data)


def _worksheet_enrichment() -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Attach latest pipeline match/receiving to worksheet view when available."""
    try:
        latest = get_latest_pipeline()
    except Exception:
        return None, None
    if not latest:
        return None, None
    match = None
    receiving = None
    try:
        mid = latest.get("match_run_id")
        if mid:
            match = load_match_run(str(mid))
    except FileNotFoundError:
        match = None
    try:
        rid = latest.get("receiving_run_id")
        if rid:
            receiving = load_receiving_run(str(rid))
    except FileNotFoundError:
        receiving = None
    return match, receiving


def _pdf_documents_for_worksheet(order_id: str | None = None) -> list[dict[str, Any]]:
    """작업대 장끼 목록은 현재 파이프라인에 묶인 PDF만. 이전 작업 파일이 남아 있어도 섞지 않는다."""
    docs = [
        {"id": info.id, "filename": info.filename}
        for info in _list_readable_pdfs()
    ]
    try:
        latest = get_latest_pipeline()
    except Exception:
        return docs
    if not latest:
        return docs
    if order_id and str(latest.get("order_id") or "") != str(order_id):
        return docs
    allowed = {str(doc_id) for doc_id in (latest.get("document_ids") or []) if doc_id}
    if not allowed:
        return docs
    return [doc for doc in docs if str(doc.get("id")) in allowed]


def _enriched_worksheet_view(order_id: str, *, enrich: bool = True) -> dict[str, Any]:
    match = receiving = None
    # Fast cell-save path: skip PDF scan + match/receiving reload.
    pdf_documents: list[dict[str, Any]] = []
    if enrich:
        pdf_documents = _pdf_documents_for_worksheet(order_id)
        match, receiving = _worksheet_enrichment()
        if match and str(match.get("order_id") or "") != str(order_id):
            match = None
            receiving = None
    return build_worksheet_view(
        order_id,
        match=match,
        receiving=receiving,
        pdf_documents=pdf_documents,
    )


@app.get("/api/orders/{order_id}/worksheet")
def read_order_worksheet(
    order_id: str,
    enrich: bool = Query(default=True),
) -> dict[str, Any]:
    try:
        return _enriched_worksheet_view(order_id, enrich=enrich)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/orders/{order_id}/misong-export")
def export_order_misong_csv(order_id: str, request: MisongCsvExportRequest) -> dict[str, Any]:
    """미송확인 체크 반영 → 미체크 발주0 → misong{MMDD}.csv (최종미송≥1)."""
    try:
        return build_misong_csv_bundle(
            order_id,
            keep_suppliers=request.keep_suppliers,
            zero_suppliers=request.zero_suppliers,
            receiving_run_id=request.receiving_run_id,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.patch("/api/orders/{order_id}/worksheet/cells")
def patch_order_worksheet_cells(
    order_id: str, request: WorksheetPatchRequest
) -> dict[str, Any]:
    try:
        worksheet_patch_cells(
            order_id,
            patches=[item.model_dump() for item in request.patches],
            expected_revision=request.expected_revision,
        )
        return _enriched_worksheet_view(order_id, enrich=request.enrich)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        detail = str(exc)
        code = 409 if detail.startswith("revision_conflict") else 422
        raise HTTPException(status_code=code, detail=detail) from exc


@app.post("/api/orders/{order_id}/worksheet/rows")
def add_order_worksheet_row(
    order_id: str, request: WorksheetAddRowRequest
) -> dict[str, Any]:
    try:
        worksheet_add_row(
            order_id,
            values=request.values,
            duplicate_from=request.duplicate_from,
        )
        return _enriched_worksheet_view(order_id, enrich=True)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/orders/{order_id}/worksheet/rows/{row_id}/cancel")
def cancel_order_worksheet_row(
    order_id: str, row_id: str, request: WorksheetCancelRequest
) -> dict[str, Any]:
    try:
        worksheet_cancel_row(
            order_id, row_id=row_id, reason=request.reason, status=request.status
        )
        return _enriched_worksheet_view(order_id, enrich=True)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/orders/{order_id}/worksheet/undo")
def undo_order_worksheet(order_id: str) -> dict[str, Any]:
    try:
        worksheet_undo_last(order_id)
        return _enriched_worksheet_view(order_id, enrich=True)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/orders/{order_id}/worksheet/exclude-ocr")
def exclude_worksheet_ocr(order_id: str, request: WorksheetExcludeOcrRequest) -> dict[str, Any]:
    """Mark a janggi OCR product as non-order (keep OCR original; hide from open queue)."""
    try:
        worksheet_exclude_ocr(
            order_id,
            document_id=request.document_id,
            row_id=request.row_id,
            reason=request.reason,
            match_id=request.match_id,
        )
        return _enriched_worksheet_view(order_id, enrich=request.enrich)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/supplier-aliases")
def read_supplier_aliases() -> dict[str, Any]:
    entries = list_aliases()
    return {
        "count": len(entries),
        "entries": entries,
        "review_required": sum(item.get("status") == "review_required" for item in entries),
    }


@app.post("/api/supplier-aliases")
def create_supplier_alias(request: SupplierAliasRequest) -> dict[str, Any]:
    try:
        return upsert_alias(
            order_supplier=request.order_supplier,
            alias=request.alias,
            confirm=request.confirm,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.delete("/api/supplier-aliases/{entry_id}", status_code=200)
def remove_supplier_alias(entry_id: str) -> dict[str, Any]:
    try:
        return delete_alias_entry(entry_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/receiving/auto-run")
def auto_run_receiving(request: AutoPipelineRequest) -> dict[str, Any]:
    """Upload-order follow-up: match + 미송/교환 without per-row confirmations."""
    filename_by_id = {info.id: info.filename for info in _list_readable_pdfs()}
    # 빈 목록은 '이번 작업 장끼 없음'. None만 디스크의 전체 PDF로 본다.
    if request.document_ids is None:
        document_ids = list(filename_by_id.keys())
    else:
        document_ids = list(request.document_ids)
    document_ids = [doc_id for doc_id in document_ids if not str(filename_by_id.get(doc_id, "")).startswith("공급")]
    for document_id in document_ids:
        if document_id not in filename_by_id:
            raise HTTPException(status_code=404, detail=f"PDF를 찾을 수 없습니다: {document_id}")
    try:
        return run_auto_receiving_pipeline(
            order_id=request.order_id,
            document_ids=document_ids,
            filename_by_id=filename_by_id,
            create_export=request.create_export,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/orders/match")
def create_order_match(request: OrderMatchRequest) -> dict[str, Any]:
    filename_by_id = {info.id: info.filename for info in _list_readable_pdfs()}
    if request.document_ids is None:
        document_ids = list(filename_by_id.keys())
    else:
        document_ids = list(request.document_ids)
    for document_id in document_ids:
        if document_id not in filename_by_id:
            raise HTTPException(status_code=404, detail=f"PDF를 찾을 수 없습니다: {document_id}")
    try:
        return match_order_to_ocr(
            order_id=request.order_id,
            document_ids=document_ids,
            filename_by_id=filename_by_id,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/orders/match/{match_run_id}")
def read_order_match(match_run_id: str) -> dict[str, Any]:
    try:
        return load_match_run(match_run_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.put("/api/orders/match/{match_run_id}/items/{match_id}")
def update_order_match_item(
    match_run_id: str,
    match_id: str,
    request: MatchOverrideRequest,
) -> dict[str, Any]:
    try:
        result = override_match(
            match_run_id=match_run_id,
            match_id=match_id,
            order_excel_row=request.order_excel_row,
            ocr_document_id=request.ocr_document_id,
            ocr_row_id=request.ocr_row_id,
            clear=request.clear,
            disposition=request.disposition,
            disposition_reason=request.disposition_reason,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # Keep workbench exceptions/KPI in sync with stored match state.
    try:
        latest = get_latest_pipeline()
        if latest and str(latest.get("match_run_id") or "") == match_run_id:
            refresh_pipeline_work_state(str(latest.get("pipeline_id") or ""))
    except (FileNotFoundError, ValueError, OSError):
        pass
    return result


@app.post("/api/receiving/calculate")
def calculate_receiving(request: ReceivingCalculateRequest) -> dict[str, Any]:
    try:
        return apply_receiving_rules(request.match_run_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/orders/{order_id}/supplier-rows")
def order_rows_for_supplier(
    order_id: str,
    supplier: str = Query(default=""),
    match_run_id: str = Query(default=""),
) -> dict[str, Any]:
    """Order excel rows for one supplier — OCR-empty or absent-from-receipt manual qty."""
    try:
        rows = list_order_rows_for_supplier(
            order_id=order_id,
            supplier=supplier or None,
            match_run_id=match_run_id or None,
        )
        saved = load_manual_entries(order_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "order_id": order_id,
        "supplier": supplier or None,
        "match_run_id": match_run_id or None,
        "rows": rows,
        "manual_entries": saved.get("entries") or [],
        "by_document": saved.get("by_document") or {},
    }


@app.post("/api/receiving/manual-order-qty")
def save_manual_order_qty(request: ManualOrderQtyRequest) -> dict[str, Any]:
    """Save receive/misong qty for OCR-empty docs (e.g. 모아모아) and refresh pipeline."""
    try:
        saved = save_manual_entries(
            order_id=request.order_id,
            document_id=request.document_id,
            supplier=request.supplier,
            entries=[item.model_dump() for item in request.entries],
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    pipeline = None
    try:
        pipeline = refresh_pipeline_work_state(
            request.pipeline_id,
            rematch=False,
            reapply_receiving=True,
        )
    except (FileNotFoundError, ValueError, OSError):
        # No pipeline yet — still persist manual entries for later calculate.
        pipeline = None
    return {
        "ok": True,
        "manual": saved,
        "document_done": document_manual_done(request.order_id, request.document_id),
        "pipeline": (
            {
                "pipeline_id": pipeline.get("pipeline_id"),
                "summary": pipeline.get("summary"),
                "exceptions": pipeline.get("exceptions"),
                "csv_skipped": pipeline.get("csv_skipped"),
                "match_run_id": pipeline.get("match_run_id"),
                "receiving_run_id": pipeline.get("receiving_run_id"),
                "exceptions_synced_at": pipeline.get("exceptions_synced_at"),
            }
            if pipeline
            else None
        ),
    }


@app.get("/api/receiving/history")
def receiving_history(limit: int = 40) -> dict[str, Any]:
    """List local auto-pipeline runs from storage (Local-first history, read-only)."""
    return list_processing_history(limit=limit)


@app.get("/api/receiving/pipelines/latest")
def receiving_pipeline_latest() -> dict[str, Any]:
    """Restore newest pipeline; sync exceptions/KPI from live reviews+matches."""
    payload = get_latest_pipeline()
    if payload is None:
        return {"pipeline": None}
    try:
        payload = refresh_pipeline_work_state(str(payload.get("pipeline_id") or ""))
    except (FileNotFoundError, ValueError, OSError):
        pass
    return {"pipeline": payload}


@app.post("/api/receiving/pipelines/latest/refresh")
def receiving_pipeline_latest_refresh(
    rematch: bool = Query(default=False),
) -> dict[str, Any]:
    """Rebuild exceptions + KPI from live match/reviews into the latest pipeline.

    Pass rematch=true to re-run auto matching (manual links preserved).
    """
    try:
        payload = refresh_pipeline_work_state(rematch=rematch)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"pipeline": payload}


@app.post("/api/receiving/pipelines/{pipeline_id}/refresh")
def receiving_pipeline_refresh(
    pipeline_id: str,
    rematch: bool = Query(default=False),
) -> dict[str, Any]:
    try:
        payload = refresh_pipeline_work_state(pipeline_id, rematch=rematch)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"pipeline": payload}


@app.get("/api/receiving/pipelines/{pipeline_id}")
def receiving_pipeline_detail(pipeline_id: str) -> dict[str, Any]:
    try:
        return load_pipeline(pipeline_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# Static /receiving/* paths MUST be registered before /receiving/{receiving_run_id}
# or POST paths like /export and /misong-export are swallowed as 405.
@app.post("/api/receiving/export")
def export_receiving(request: ReceivingExportRequest) -> dict[str, Any]:
    statuses = [
        sync_document_status_from_existing(
            document_id=info.id,
            filename=info.filename,
            dpi=200,
            source="rendered",
        )
        for info in _list_readable_pdfs()
    ]
    try:
        return build_export_bundle(
            request.receiving_run_id,
            pdf_total=len(statuses),
            ocr_success=sum(item.get("status") == "success" for item in statuses),
            ocr_failed=sum(item.get("status") == "failed" for item in statuses),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/receiving/exports/{export_id}/{kind}")
def download_receiving_export(export_id: str, kind: str) -> FileResponse:
    try:
        path = resolve_export_file(export_id, kind)
        download_name = resolve_export_download_name(export_id, kind)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    media = {
        "receiving_csv": "text/csv",
        "complete_xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "exchange_csv": "text/csv",
        "summary_json": "application/json",
        "misong_csv": "text/csv",
    }.get(kind, "application/octet-stream")
    return FileResponse(path, media_type=media, filename=download_name)


@app.get("/api/receiving/{receiving_run_id}")
def read_receiving(receiving_run_id: str) -> dict[str, Any]:
    try:
        return load_receiving_run(receiving_run_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/pdfs", response_model=list[PdfInfo])
def list_pdfs() -> list[PdfInfo]:
    return _list_readable_pdfs()


@app.get("/api/pdfs/purge-preview")
def pdfs_purge_preview() -> dict[str, Any]:
    """Preview scoped vault clear-all (janggi PDFs only; learning/history preserved)."""
    return preview_vault_purge(
        originals_path=OriginalsPath,
        zip_uploads_path=ZipUploadsPath,
    )


@app.post("/api/pdfs/purge-all")
def pdfs_purge_all(request: VaultPurgeRequest) -> dict[str, Any]:
    """Delete all janggi PDFs and document-linked OCR/review artifacts."""
    if not request.confirm:
        raise HTTPException(
            status_code=400,
            detail="장끼 전체 삭제는 confirm=true 가 필요합니다.",
        )
    result = purge_all_vault(
        originals_path=OriginalsPath,
        zip_uploads_path=ZipUploadsPath,
        rendered_path=RenderedPath,
        preprocessed_path=ResultsPath,
    )
    result["preserved_paths"] = verify_preserved_paths(BackendPath)
    return result


@app.get("/api/system/test-reset/preview")
def test_reset_preview() -> dict[str, Any]:
    return preview_test_reset(
        originals_path=OriginalsPath,
        zip_uploads_path=ZipUploadsPath,
    )


@app.post("/api/system/test-reset")
def test_reset_run(request: TestResetRequest) -> dict[str, Any]:
    if not request.confirm:
        raise HTTPException(status_code=400, detail="테스트 초기화는 confirm=true 가 필요합니다.")
    result = reset_test_data(
        originals_path=OriginalsPath,
        zip_uploads_path=ZipUploadsPath,
        rendered_path=RenderedPath,
        preprocessed_path=ResultsPath,
    )
    result["preserved_paths"] = verify_preserved_paths(BackendPath)
    return result


@app.get("/api/system/session")
def system_session_status() -> dict[str, Any]:
    preview = preview_test_reset(
        originals_path=OriginalsPath,
        zip_uploads_path=ZipUploadsPath,
    )
    extras = preview.get("extra_counts") or {}
    work_files = (
        int(preview.get("document_count") or 0)
        + int(preview.get("zip_count") or 0)
        + int(extras.get("orders") or 0)
        + int(extras.get("pipelines") or 0)
        + int(extras.get("exports") or 0)
    )
    marker = load_session_state()
    # Marker can mark UI session inactive, but never implies files were deleted.
    marker_active = marker.get("active") is not False
    return {
        "mode": "test",
        "active": bool(work_files > 0 and marker_active),
        "work_files_present": work_files > 0,
        "session_marker": marker,
        "temp_counts": {
            "pdfs": preview.get("document_count") or 0,
            "zips": preview.get("zip_count") or 0,
            **extras,
        },
        "learning": learning_status(),
        # Destructive delete list applies ONLY to explicit test-reset / purge APIs.
        "will_delete_on_test_reset": preview.get("will_delete"),
        "will_preserve_on_test_reset": preview.get("will_preserve"),
        "session_end_deletes_data": False,
        "notes": [
            "POST /api/system/session/end only flips the session marker; it does not delete PDFs/OCR/pipelines.",
            "Destructive wipe remains POST /api/system/test-reset and PDF purge APIs with confirm=true.",
        ],
    }


@app.post("/api/system/session/end")
def system_session_end(request: TestResetRequest) -> dict[str, Any]:
    """End UI work session without deleting PDFs, OCR, pipelines, reviews, or learning."""
    if not request.confirm:
        raise HTTPException(status_code=400, detail="세션 종료는 confirm=true 가 필요합니다.")
    marker = mark_session_ended(reason="api_session_end")
    return {
        "ok": True,
        "session": "ended",
        "destructive": False,
        "deleted": False,
        "session_marker": marker,
        "learning": learning_status(),
        "preserved_paths": verify_preserved_paths(BackendPath),
        "notes": [
            "No PDFs, OCR results, pipelines, reviews, matches, orders, or learning files were deleted.",
            "Use POST /api/system/test-reset with confirm=true only when an explicit wipe is required.",
        ],
    }


@app.post("/api/orders/option-suggestions")
def order_option_suggestions(request: OptionSuggestRequest) -> dict[str, Any]:
    try:
        return suggest_order_option_candidates(
            order_id=request.order_id,
            supplier=request.supplier,
            product_name=request.product_name,
            color=request.color,
            size=request.size,
            limit=request.limit,
            browse_all=request.browse_all,
            search=request.search,
            any_supplier=request.any_supplier
            or (request.supplier_scope in {"all", "other"}),
            supplier_scope=request.supplier_scope,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc) or "발주 엑셀을 찾을 수 없습니다.") from exc


@app.post("/api/orders/option-rules")
def save_order_option_rule(request: OptionRuleRequest) -> dict[str, Any]:
    return upsert_option_rule(
        supplier=request.supplier,
        product_name=request.product_name,
        kind=request.kind,
        janggi_value=request.janggi_value,
        order_value=request.order_value,
        conflict_mode=request.conflict_mode,
    )


@app.post("/api/pdfs", response_model=UploadBatch)
async def upload_pdfs(files: list[UploadFile] = File(...)) -> UploadBatch:
    """Upload one or more PDF files, or ZIP archives that contain PDFs."""
    uploaded: list[PdfInfo] = []
    errors: list[UploadIssue] = []
    duplicates: list[DuplicateUpload] = []

    for upload in files:
        original_name = upload.filename or "이름 없는 파일"
        try:
            payload = await upload.read()
            lower_name = original_name.lower()
            if lower_name.endswith(".zip"):
                zip_name = _safe_zip_filename(original_name)
                zip_id = str(uuid.uuid4())
                zip_path = ZipUploadsPath / f"{zip_id}__{zip_name}"
                zip_path.write_bytes(payload)
                try:
                    members = extract_pdf_members(payload)
                except ZipIngestError:
                    zip_path.unlink(missing_ok=True)
                    raise
                for member_name, member_bytes in members:
                    try:
                        uploaded.append(_store_pdf_bytes(member_name, member_bytes))
                    except DuplicatePdfError as duplicate_exc:
                        duplicates.append(
                            DuplicateUpload(
                                **duplicate_issue_payload(
                                    filename=f"{original_name}/{member_name}",
                                    existing_id=duplicate_exc.existing_id,
                                    existing_filename=duplicate_exc.existing_filename,
                                    content_sha256=duplicate_exc.content_sha256,
                                )
                            )
                        )
                    except Exception as member_exc:
                        message = (
                            str(member_exc)
                            if isinstance(member_exc, ValueError)
                            else "ZIP 내부 PDF를 저장하지 못했습니다."
                        )
                        errors.append(
                            UploadIssue(
                                filename=f"{original_name}/{member_name}",
                                message=message,
                            )
                        )
            elif lower_name.endswith(".pdf"):
                try:
                    uploaded.append(_store_pdf_bytes(_safe_filename(original_name), payload))
                except DuplicatePdfError as duplicate_exc:
                    duplicates.append(
                        DuplicateUpload(
                            **duplicate_issue_payload(
                                filename=original_name,
                                existing_id=duplicate_exc.existing_id,
                                existing_filename=duplicate_exc.existing_filename,
                                content_sha256=duplicate_exc.content_sha256,
                            )
                        )
                    )
            else:
                raise ValueError("PDF 또는 ZIP 파일만 업로드할 수 있습니다.")
        except DuplicatePdfError as duplicate_exc:
            duplicates.append(
                DuplicateUpload(
                    **duplicate_issue_payload(
                        filename=original_name,
                        existing_id=duplicate_exc.existing_id,
                        existing_filename=duplicate_exc.existing_filename,
                        content_sha256=duplicate_exc.content_sha256,
                    )
                )
            )
        except Exception as exc:
            message = (
                str(exc)
                if isinstance(exc, (ValueError, ZipIngestError))
                else "파일을 읽거나 저장하지 못했습니다."
            )
            errors.append(UploadIssue(filename=original_name, message=message))
        finally:
            await upload.close()

    return UploadBatch(files=uploaded, errors=errors, duplicates=duplicates)


@app.delete("/api/pdfs/{document_id}", status_code=204)
def delete_pdf(document_id: str) -> None:
    path = _document_path(document_id)
    path.unlink()
    unregister_document(OriginalsPath, document_id)
    shutil.rmtree(RenderedPath / document_id, ignore_errors=True)
    shutil.rmtree(ResultsPath / document_id, ignore_errors=True)
    delete_ocr_results_for_document(document_id)
    (OCRStatusPath / f"{document_id}.json").unlink(missing_ok=True)


@app.post("/api/pdfs/{document_id}/render", response_model=RenderResult)
def render_pdf(document_id: str, dpi: int = Query(default=200)) -> RenderResult:
    _validate_dpi(dpi)
    path = _document_path(document_id)
    output_directory = RenderedPath / document_id / str(dpi)
    output_directory.mkdir(parents=True, exist_ok=True)
    pages: list[RenderedPage] = []

    try:
        with pymupdf.open(path) as document:
            for page_index, page in enumerate(document):
                page_number = page_index + 1
                output_path = _render_path(document_id, dpi, page_number)
                pixmap = page.get_pixmap(dpi=dpi, alpha=False)
                pixmap.save(output_path)
                pages.append(
                    RenderedPage(
                        page_number=page_number,
                        url=f"/api/pdfs/{document_id}/pages/{page_number}/rendered?dpi={dpi}",
                        width=pixmap.width,
                        height=pixmap.height,
                    )
                )
    except Exception as exc:
        raise HTTPException(status_code=422, detail="PDF 페이지 변환에 실패했습니다.") from exc

    return RenderResult(document_id=document_id, dpi=dpi, pages=pages)


@app.get("/api/pdfs/{document_id}/pages/{page_number}/rendered")
def get_rendered_page(
    document_id: str,
    page_number: int,
    dpi: int = Query(default=200),
) -> FileResponse:
    _validate_dpi(dpi)
    _document_path(document_id)
    image_path = _render_path(document_id, dpi, page_number)
    if not image_path.is_file():
        raise HTTPException(status_code=404, detail="먼저 해당 DPI로 PDF를 변환해 주세요.")
    return FileResponse(image_path, media_type="image/png")


def _deskew(image: np.ndarray) -> np.ndarray:
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    height, width = gray.shape[:2]
    scale = min(1.0, 1000 / max(height, width))
    if scale < 1.0:
        sample = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    else:
        sample = gray
    binary = cv2.threshold(sample, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    points = cv2.findNonZero(binary)
    if points is None:
        return image
    angle = cv2.minAreaRect(points)[-1]
    angle = -(90 + angle) if angle < -45 else -angle
    if abs(angle) < 0.15 or abs(angle) > 25:
        return image
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
    border = 255 if image.ndim == 2 else (255, 255, 255)
    return cv2.warpAffine(
        image,
        matrix,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=border,
    )


def _apply_preprocessing(image: np.ndarray, options: PreprocessOptions) -> np.ndarray:
    if options.grayscale and image.ndim == 3:
        image = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    if options.contrast:
        image = cv2.convertScaleAbs(image, alpha=1.45, beta=0)
    if options.denoise:
        if image.ndim == 2:
            image = cv2.fastNlMeansDenoising(image, None, 10, 7, 21)
        else:
            image = cv2.fastNlMeansDenoisingColored(image, None, 10, 10, 7, 21)
    if options.sharpen:
        kernel = np.array([[0, -1, 0], [-1, 5, -1], [0, -1, 0]])
        image = cv2.filter2D(image, -1, kernel)
    if options.deskew:
        image = _deskew(image)
    if options.binarize:
        gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        image = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
    return image


@app.post("/api/pdfs/{document_id}/pages/{page_number}/preprocess")
def preprocess_page(
    document_id: str,
    page_number: int,
    options: PreprocessOptions,
    dpi: int = Query(default=200),
) -> dict[str, str | int]:
    _validate_dpi(dpi)
    _document_path(document_id)
    source_path = _render_path(document_id, dpi, page_number)
    if not source_path.is_file():
        raise HTTPException(status_code=404, detail="먼저 해당 DPI로 PDF를 변환해 주세요.")

    encoded_source = np.fromfile(source_path, dtype=np.uint8)
    image = cv2.imdecode(encoded_source, cv2.IMREAD_COLOR)
    if image is None:
        raise HTTPException(status_code=422, detail="원본 페이지 이미지를 읽지 못했습니다.")

    result = _apply_preprocessing(image, options)
    output_path = _result_path(document_id, dpi, page_number)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    encoded_result = cv2.imencode(".png", result)[1]
    encoded_result.tofile(output_path)
    return {
        "page_number": page_number,
        "url": f"/api/pdfs/{document_id}/pages/{page_number}/processed?dpi={dpi}",
    }


@app.get("/api/pdfs/{document_id}/pages/{page_number}/processed")
def get_processed_page(
    document_id: str,
    page_number: int,
    dpi: int = Query(default=200),
) -> FileResponse:
    _validate_dpi(dpi)
    _document_path(document_id)
    image_path = _result_path(document_id, dpi, page_number)
    if not image_path.is_file():
        raise HTTPException(status_code=404, detail="전처리 결과가 아직 없습니다.")
    return FileResponse(image_path, media_type="image/png")


@app.post("/api/ocr/run")
def run_local_ocr(request: OCRRunRequest) -> dict[str, Any]:
    document_records: list[tuple[str, str, Path]] = []
    unique_ids = list(dict.fromkeys(request.document_ids))
    for document_id in unique_ids:
        path = _document_path(document_id)
        info = _pdf_info(path)
        document_records.append((info.id, info.filename, path))

    try:
        return run_ocr_batch(
            run_id=str(uuid.uuid4()),
            documents=document_records,
            dpis=list(dict.fromkeys(request.dpis)),
            source=request.source,
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"로컬 OCR 실행에 실패했습니다: {exc}") from exc


@app.get("/api/ocr/status")
def list_ocr_document_status(
    dpi: int = Query(default=200),
    source: OCRSource = Query(default="rendered"),
) -> dict[str, Any]:
    _validate_ocr_dpi(dpi)
    statuses: list[dict[str, Any]] = []
    for info in _list_readable_pdfs():
        statuses.append(
            sync_document_status_from_existing(
                document_id=info.id,
                filename=info.filename,
                dpi=dpi,  # type: ignore[arg-type]
                source=source,
            )
        )
    summary = {
        "total": len(statuses),
        "success": sum(item["status"] == "success" for item in statuses),
        "failed": sum(item["status"] == "failed" for item in statuses),
        "pending": sum(item["status"] == "pending" for item in statuses),
        "running": sum(item["status"] == "running" for item in statuses),
    }
    return {"dpi": dpi, "source": source, "summary": summary, "documents": statuses}


@app.get("/api/ocr/status/{document_id}")
def read_ocr_document_status(
    document_id: str,
    dpi: int = Query(default=200),
    source: OCRSource = Query(default="rendered"),
) -> dict[str, Any]:
    _validate_ocr_dpi(dpi)
    path = _document_path(document_id)
    info = _pdf_info(path)
    return sync_document_status_from_existing(
        document_id=info.id,
        filename=info.filename,
        dpi=dpi,  # type: ignore[arg-type]
        source=source,
    )


@app.post("/api/ocr/batch")
def run_ocr_documents_batch(request: OCRBatchRequest) -> dict[str, Any]:
    """Run OCR for many uploaded PDFs with per-file success/failure tracking.

    Successful documents are skipped unless force=true. only_failed retries failed
    files only. Existing OCR JSON/manifest folders are never overwritten.
    """
    if request.force and request.only_failed:
        raise HTTPException(
            status_code=422,
            detail="force와 only_failed를 동시에 사용할 수 없습니다.",
        )

    if request.document_ids:
        unique_ids = list(dict.fromkeys(request.document_ids))
        document_records: list[tuple[str, str, Path]] = []
        for document_id in unique_ids:
            path = _document_path(document_id)
            info = _pdf_info(path)
            document_records.append((info.id, info.filename, path))
    else:
        document_records = [
            (info.id, info.filename, _document_path(info.id))
            for info in _list_readable_pdfs()
        ]

    if not document_records:
        raise HTTPException(status_code=422, detail="OCR할 PDF가 없습니다.")

    try:
        return run_documents_ocr(
            documents=document_records,
            dpi=request.dpi,
            source=request.source,
            force=request.force,
            only_failed=request.only_failed,
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"일괄 OCR 실행에 실패했습니다: {exc}") from exc


@app.post("/api/ocr/documents/{document_id}/retry")
def retry_failed_document_ocr(
    document_id: str,
    dpi: int = Query(default=200),
    source: OCRSource = Query(default="rendered"),
) -> dict[str, Any]:
    _validate_ocr_dpi(dpi)
    path = _document_path(document_id)
    info = _pdf_info(path)
    current = get_document_status(document_id) or sync_document_status_from_existing(
        document_id=info.id,
        filename=info.filename,
        dpi=dpi,  # type: ignore[arg-type]
        source=source,
    )
    if current.get("status") == "success" and current.get("last_run_id"):
        # Explicit retry of a single file always re-runs that file only.
        pass
    return run_documents_ocr(
        documents=[(info.id, info.filename, path)],
        dpi=dpi,  # type: ignore[arg-type]
        source=source,
        force=True,
        only_failed=False,
    )


@app.get("/api/ocr/runs/{run_id}/documents/{document_id}/pages/{page_number}")
def read_ocr_page(
    run_id: str,
    document_id: str,
    page_number: int,
    dpi: int = Query(default=200),
    source: OCRSource = Query(default="rendered"),
) -> dict[str, Any]:
    _validate_ocr_dpi(dpi)
    _document_path(document_id)
    try:
        return get_ocr_page(_normalize_run_id(run_id), document_id, dpi, source, page_number)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get(
    "/api/ocr/runs/{run_id}/documents/{document_id}/pages/{page_number}/product-analysis",
    response_model=OCRProductAnalysisResponse,
)
def analyze_ocr_product_rows(
    run_id: str,
    document_id: str,
    page_number: int,
    dpi: int = Query(default=200),
    source: OCRSource = Query(default="rendered"),
) -> OCRProductAnalysisResponse:
    _validate_ocr_dpi(dpi)
    path = _document_path(document_id)
    info = _pdf_info(path)
    normalized_run_id = _normalize_run_id(run_id)
    try:
        structured = structure_stored_ocr_page(
            run_id=normalized_run_id,
            document_id=document_id,
            page_number=page_number,
            dpi=dpi,  # type: ignore[arg-type]
            source=source,
            filename=info.filename,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail=f"저장된 OCR 결과를 분석할 수 없습니다: {exc}",
        ) from exc
    return OCRProductAnalysisResponse(**structured)


@app.post("/api/ocr/structure")
def structure_ocr_documents(request: OCRStructureRequest) -> dict[str, Any]:
    """Structure successful OCR pages into product rows and optional sidecars."""
    if request.document_ids:
        unique_ids = list(dict.fromkeys(request.document_ids))
    else:
        unique_ids = [info.id for info in _list_readable_pdfs()]

    results: list[dict[str, Any]] = []
    for document_id in unique_ids:
        path = _document_path(document_id)
        info = _pdf_info(path)
        sync_document_status_from_existing(
            document_id=info.id,
            filename=info.filename,
            dpi=request.dpi,
            source=request.source,
        )
        success = find_latest_successful_run(
            info.id,
            dpi=request.dpi,
            source=request.source,
        )
        if success is None or not success.get("run_id"):
            results.append(
                {
                    "document_id": info.id,
                    "filename": info.filename,
                    "status": "skipped",
                    "reason": "no_successful_ocr",
                }
            )
            continue
        try:
            structured = structure_stored_ocr_page(
                run_id=str(success["run_id"]),
                document_id=info.id,
                page_number=request.page_number,
                dpi=request.dpi,
                source=request.source,
                filename=info.filename,
            )
            if request.save:
                structured = save_structure_sidecar(structured)
            results.append(
                {
                    "document_id": info.id,
                    "filename": info.filename,
                    "status": "structured",
                    "structure_id": structured.get("structure_id"),
                    "run_id": structured["run_id"],
                    "supplier_display_name": structured.get("supplier_display_name"),
                    "supplier_status": structured.get("supplier_status"),
                    "product_row_candidate_count": structured["product_row_candidate_count"],
                    "review_required_row_count": structured["review_required_row_count"],
                    "auto_confirmable_row_count": structured["auto_confirmable_row_count"],
                    "blocked_row_count": structured["blocked_row_count"],
                    "sale_row_count": structured["sale_row_count"],
                    "return_row_count": structured["return_row_count"],
                    "exchange_row_count": structured["exchange_row_count"],
                }
            )
        except Exception as exc:
            results.append(
                {
                    "document_id": info.id,
                    "filename": info.filename,
                    "status": "failed",
                    "reason": str(exc),
                }
            )

    return {
        "dpi": request.dpi,
        "source": request.source,
        "page_number": request.page_number,
        "summary": {
            "total": len(results),
            "structured": sum(item["status"] == "structured" for item in results),
            "failed": sum(item["status"] == "failed" for item in results),
            "skipped": sum(item["status"] == "skipped" for item in results),
        },
        "documents": results,
    }


@app.get("/api/ocr/structures")
def list_structured_ocr_results(
    supplier: str | None = Query(default=None),
) -> dict[str, Any]:
    records = list_structure_sidecars()
    if supplier:
        needle = supplier.casefold()
        records = [
            item
            for item in records
            if str(item.get("supplier_display_name") or "").casefold() == needle
        ]
    return {"count": len(records), "structures": records}


@app.get("/api/ocr/structures/{structure_id}")
def read_structured_ocr_result(structure_id: str) -> dict[str, Any]:
    try:
        return get_structure_sidecar(structure_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="구조화 결과를 찾을 수 없습니다.") from exc


@app.get("/api/ocr/reviews")
def list_ocr_reviews(
    dpi: int = Query(default=200),
    source: OCRSource = Query(default="rendered"),
) -> dict[str, Any]:
    _validate_ocr_dpi(dpi)
    filename_by_id = {info.id: info.filename for info in _list_readable_pdfs()}
    summaries = list_review_summaries(
        filename_by_id=filename_by_id,
        dpi=dpi,
        source=source,
    )
    return {
        "count": len(summaries),
        "summary": {
            "documents": len(summaries),
            "confirmed_rows": sum(item.get("confirmed_row_count") or 0 for item in summaries),
            "pending_rows": sum(item.get("pending_row_count") or 0 for item in summaries),
        },
        "documents": summaries,
    }


@app.get("/api/ocr/reviews/{document_id}")
def read_ocr_review(
    document_id: str,
    dpi: int = Query(default=200),
    source: OCRSource = Query(default="rendered"),
    page_number: int = Query(default=1, ge=1),
) -> dict[str, Any]:
    _validate_ocr_dpi(dpi)
    path = _document_path(document_id)
    info = _pdf_info(path)
    try:
        return merge_review_view(
            document_id=info.id,
            filename=info.filename,
            dpi=dpi,
            source=source,
            page_number=page_number,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.put("/api/ocr/reviews/{document_id}/supplier")
def update_review_supplier(document_id: str, request: ReviewSupplierRequest) -> dict[str, Any]:
    path = _document_path(document_id)
    info = _pdf_info(path)
    try:
        return confirm_supplier(
            document_id=info.id,
            filename=info.filename,
            supplier_name=request.supplier_name,
            dpi=request.dpi,
            source=request.source,
            page_number=request.page_number,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/ocr/reviews/supplier-batch-confirm")
def update_review_supplier_batch(request: ReviewSupplierBatchRequest) -> dict[str, Any]:
    filename_by_id: dict[str, str | None] = {}
    for document_id in request.document_ids:
        path = _document_path(document_id)
        info = _pdf_info(path)
        filename_by_id[info.id] = info.filename
    try:
        return batch_confirm_supplier(
            document_ids=list(filename_by_id.keys()),
            supplier_name=request.supplier_name,
            filename_by_id=filename_by_id,
            dpi=request.dpi,
            source=request.source,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _sync_pipeline_after_review() -> dict[str, Any] | None:
    """Persist rebuilt exceptions/KPI after review confirm (best-effort)."""
    try:
        return refresh_pipeline_work_state()
    except (FileNotFoundError, ValueError, OSError):
        return None


@app.put("/api/ocr/reviews/{document_id}/rows/{row_id}")
def update_review_row(
    document_id: str,
    row_id: str,
    request: ReviewRowRequest,
) -> dict[str, Any]:
    path = _document_path(document_id)
    info = _pdf_info(path)
    try:
        merged = save_row_review(
            document_id=info.id,
            filename=info.filename,
            row_id=row_id,
            fields=request.fields.model_dump(),
            row_type=request.row_type,
            confirm=request.confirm,
            dpi=request.dpi,
            source=request.source,
            page_number=request.page_number,
            circled_receive=request.circled_receive,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    pipeline = None
    if request.confirm and request.order_excel_row is not None:
        try:
            pipeline = link_ocr_row_in_latest_pipeline(
                document_id=info.id,
                row_id=row_id,
                order_excel_row=request.order_excel_row,
                pipeline_id=request.pipeline_id,
            )
            # Learn supplier-scoped product code ↔ order product from operator confirm.
            try:
                order_id = (pipeline or {}).get("order_id")
                ocr_name = request.fields.product_name if request.fields else None
                code = primary_product_code(ocr_name)
                if order_id:
                    workbook = get_order_workbook(str(order_id))
                    order_row = next(
                        (
                            row
                            for row in (workbook.get("rows") or [])
                            if row.get("excel_row") == request.order_excel_row
                        ),
                        None,
                    )
                    if order_row and order_row.get("product_name"):
                        if code:
                            upsert_product_code_link(
                                supplier=order_row.get("supplier"),
                                ocr_code=code.get("normalized"),
                                order_product_name=order_row.get("product_name"),
                                ocr_product_name=str(ocr_name) if ocr_name else None,
                            )
                        if ocr_name:
                            upsert_product_name_link(
                                supplier=order_row.get("supplier"),
                                ocr_product_name=str(ocr_name),
                                order_product_name=order_row.get("product_name"),
                            )
            except (FileNotFoundError, ValueError, OSError, TypeError, AttributeError):
                pass
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    elif request.confirm:
        pipeline = _sync_pipeline_after_review()

    if pipeline is not None:
        merged = dict(merged)
        merged["pipeline"] = {
            "pipeline_id": pipeline.get("pipeline_id"),
            "summary": pipeline.get("summary"),
            "exceptions": pipeline.get("exceptions"),
            "csv_skipped": pipeline.get("csv_skipped"),
            "match_run_id": pipeline.get("match_run_id"),
            "receiving_run_id": pipeline.get("receiving_run_id"),
            "exceptions_synced_at": pipeline.get("exceptions_synced_at"),
            "match_linked": bool(pipeline.get("match_linked")),
            "linked_document_id": pipeline.get("linked_document_id"),
            "linked_row_id": pipeline.get("linked_row_id"),
        }
    return merged


@app.post("/api/ocr/reviews/{document_id}/confirm-rows")
def confirm_review_rows(
    document_id: str,
    request: ReviewConfirmRowsRequest,
) -> dict[str, Any]:
    path = _document_path(document_id)
    info = _pdf_info(path)
    try:
        merged = confirm_rows_for_document(
            document_id=info.id,
            filename=info.filename,
            row_ids=request.row_ids,
            dpi=request.dpi,
            source=request.source,
            page_number=request.page_number,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    pipeline = _sync_pipeline_after_review()
    if pipeline is not None:
        merged = dict(merged)
        merged["pipeline"] = {
            "pipeline_id": pipeline.get("pipeline_id"),
            "summary": pipeline.get("summary"),
            "exceptions": pipeline.get("exceptions"),
            "csv_skipped": pipeline.get("csv_skipped"),
            "match_run_id": pipeline.get("match_run_id"),
            "receiving_run_id": pipeline.get("receiving_run_id"),
            "exceptions_synced_at": pipeline.get("exceptions_synced_at"),
        }
    return merged


@app.put("/api/ocr/runs/{run_id}/documents/{document_id}/pages/{page_number}/edits")
def update_ocr_edits(
    run_id: str,
    document_id: str,
    page_number: int,
    request: OCREditRequest,
    dpi: int = Query(default=200),
    source: OCRSource = Query(default="rendered"),
) -> dict[str, Any]:
    _validate_ocr_dpi(dpi)
    normalized_run_id = _normalize_run_id(run_id)
    _document_path(document_id)
    try:
        page_data = get_ocr_page(normalized_run_id, document_id, dpi, source, page_number)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    original_ids = {item["item_id"] for item in page_data["result"]["items"]}
    edit_ids = [item.item_id for item in request.items]
    if len(edit_ids) != len(set(edit_ids)) or set(edit_ids) != original_ids:
        raise HTTPException(status_code=422, detail="수정 항목은 원본 OCR 항목과 동일해야 합니다.")

    return save_ocr_edits(
        normalized_run_id,
        document_id,
        dpi,
        source,
        page_number,
        [item.model_dump() for item in request.items],
    )


@app.get("/api/pdfs/{document_id}/ocr/runs")
def list_document_ocr_runs(document_id: str) -> list[dict[str, Any]]:
    info_path = _document_path(document_id)
    document_info = _pdf_info(info_path)
    return list_ocr_runs(document_info.id)