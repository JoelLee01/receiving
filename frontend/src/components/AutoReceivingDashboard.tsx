"use client";

import { useEffect, useRef, useState } from "react";
import type { ChangeEvent, DragEvent } from "react";
import { exportDateStamp } from "../lib/api";

type PdfDocument = {
  id: string;
  filename: string;
  page_count: number;
  size_bytes: number;
};

type OcrStatusResponse = {
  summary: {
    total: number;
    success: number;
    failed: number;
    pending: number;
    running: number;
  };
  documents?: Array<{
    document_id: string;
    filename: string;
    status: string;
  }>;
};

type PipelineSummary = {
  ocr_product_rows?: number;
  auto_confirmable_ocr?: number;
  usable_ocr?: number;
  pending_ocr_not_ready?: number;
  order_rows?: number;
  auto_matched_order_rows?: number;
  match_review_required?: number;
  unmatched_order_rows?: number;
  receivable_lines?: number;
  received_qty_total?: number;
  missing_qty_total?: number;
  exchange_count?: number;
  receiving_review_required?: number;
  operator_action_required?: number;
  csv_skipped_matched?: number;
  exception_count?: number;
  janggi_product_rows?: number;
  janggi_usable_rows?: number;
  janggi_linked_to_order?: number;
  janggi_order_link_rate?: number | null;
  janggi_extract_rate?: number | null;
  janggi_qty_extract_rate?: number | null;
  auto_receive_rate?: number | null;
  exception_review_rate?: number | null;
  exception_review_lines?: number;
  order_rows_not_in_janggi?: number;
};

type CsvSkipped = {
  supplier?: string;
  product_name?: string;
  option?: string;
  process_status?: string;
  reasons?: string[];
  review_required?: boolean;
  row_type?: string;
};

type ExceptionItem = {
  kind: "ocr" | "receiving";
  document_id?: string;
  filename?: string;
  row_id?: string;
  supplier?: string;
  product_name?: string | null;
  option?: string;
  color?: string | null;
  size?: string | null;
  quantity?: number | null;
  row_type?: string;
  raw_texts?: string[];
  process_status?: string;
  reasons?: string[];
  review_required?: boolean;
  include_in_receiving_csv?: boolean;
};

type PipelineResult = {
  pipeline_id: string;
  match_run_id: string;
  receiving_run_id: string;
  export_id?: string | null;
  summary: PipelineSummary;
  export?: { export_id: string } | null;
  csv_skipped?: CsvSkipped[];
  exceptions?: ExceptionItem[];
};

type UploadResult = {
  files: PdfDocument[];
  errors: { filename: string; message: string }[];
  duplicates?: { filename: string; message: string }[];
};

type OcrBatchResult = {
  summary: { success: number; failed: number; skipped: number };
};

type Props = {
  apiBase: string;
  documents: PdfDocument[];
  ocrStatus: OcrStatusResponse | null;
  onRefreshOcr: () => Promise<void>;
  onUploadPdfs: (files: File[]) => Promise<UploadResult | void>;
  onRunOcr: () => Promise<OcrBatchResult | void>;
  ocrBusy: boolean;
};

type DropKind = "pdf" | "order";
type FlowStep = "upload" | "ocr" | "order" | "match" | "export" | "review";

async function responseMessage(response: Response): Promise<string> {
  const body = await response.json().catch(() => null);
  return typeof body?.detail === "string"
    ? body.detail
    : `요청에 실패했습니다 (${response.status}).`;
}

function isPdfOrZip(file: File): boolean {
  const name = file.name.toLowerCase();
  return name.endsWith(".pdf") || name.endsWith(".zip");
}

function isOrderExcel(file: File): boolean {
  const name = file.name.toLowerCase();
  return name.endsWith(".xlsx") || name.endsWith(".xlsm") || name.endsWith(".xls");
}

function isSupportedOrderExcel(file: File): boolean {
  const name = file.name.toLowerCase();
  return name.endsWith(".xlsx") || name.endsWith(".xlsm");
}

function reasonLabel(reason: string): string {
  const map: Record<string, string> = {
    misong_marker_excluded_from_receive: "미송 기호(※) — 입고 CSV 제외 (업무 규칙)",
    exchange_or_return_not_deducted_from_receive: "반품/교환 — 입고 CSV 제외 (업무 규칙)",
    quantity_required_field_missing: "수량 없음 — 검수 필요",
    received_qty_not_numeric: "수량 불명확 — 검수 필요",
    match_review_required: "매칭 모호 — 검수 필요",
  };
  return map[reason] || reason;
}

export default function AutoReceivingDashboard({
  apiBase,
  documents,
  ocrStatus,
  onRefreshOcr,
  onUploadPdfs,
  onRunOcr,
  ocrBusy,
}: Props) {
  const pdfInput = useRef<HTMLInputElement>(null);
  const orderInput = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [pipeline, setPipeline] = useState<PipelineResult | null>(null);
  const [activeOrder, setActiveOrder] = useState<{
    order_id: string;
    filename: string;
    row_count: number;
  } | null>(null);
  const [dragOver, setDragOver] = useState<DropKind | null>(null);
  const [flowStep, setFlowStep] = useState<FlowStep>("upload");
  const [pdfProgress, setPdfProgress] = useState<{
    phase: "idle" | "upload" | "ocr" | "done";
    selected: number;
    uploaded: number;
    uploadFailed: number;
    skippedDuplicate: number;
    rejected: number;
    ocrSuccess?: number;
    ocrFailed?: number;
    ocrSkipped?: number;
  }>({
    phase: "idle",
    selected: 0,
    uploaded: 0,
    uploadFailed: 0,
    skippedDuplicate: 0,
    rejected: 0,
  });
  const [drafts, setDrafts] = useState<
    Record<string, { quantity: string; color: string; size: string; row_type: string }>
  >({});
  const [saveNotice, setSaveNotice] = useState("");

  useEffect(() => {
    void onRefreshOcr();
  }, [documents.length]);

  function ocrStatusLabel(filename: string): string {
    const hit = ocrStatus?.documents?.find(
      (item) => item.filename.toLowerCase() === filename.toLowerCase(),
    );
    if (!hit) return "대기";
    if (hit.status === "success") return "OCR 성공";
    if (hit.status === "failed") return "OCR 실패";
    if (hit.status === "running") return "OCR 중";
    return hit.status;
  }

  async function processPdfFiles(files: File[]) {
    if (!files.length) return;
    setError("");
    setNotice("");
    setFlowStep("upload");

    const rejected = files.filter((file) => !isPdfOrZip(file));
    const candidates = files.filter((file) => isPdfOrZip(file));

    if (rejected.length) {
      setError(
        `지원하지 않는 파일 ${rejected.length}개: ${rejected
          .map((file) => file.name)
          .slice(0, 5)
          .join(", ")}${rejected.length > 5 ? " …" : ""} (PDF/ZIP만 가능)`,
      );
    }

    if (!candidates.length) {
      setPdfProgress({
        phase: "done",
        selected: files.length,
        uploaded: 0,
        uploadFailed: 0,
        skippedDuplicate: 0,
        rejected: rejected.length,
      });
      setNotice("업로드할 새 PDF/ZIP이 없습니다.");
      setFlowStep(documents.length ? "ocr" : "upload");
      return;
    }

    setBusy("pdf-upload");
    setPdfProgress({
      phase: "upload",
      selected: files.length,
      uploaded: 0,
      uploadFailed: 0,
      skippedDuplicate: 0,
      rejected: rejected.length,
    });

    try {
      const result = (await onUploadPdfs(candidates)) || { files: [], errors: [], duplicates: [] };
      const skippedDuplicate = result.duplicates?.length || 0;
      setPdfProgress((current) => ({
        ...current,
        phase: result.files.length ? "ocr" : "done",
        uploaded: result.files.length,
        uploadFailed: result.errors.length,
        skippedDuplicate,
      }));
      if (!result.files.length) {
        setNotice(
          skippedDuplicate
            ? `중복 ${skippedDuplicate}건은 건너뛰었습니다. 기존 파일 OCR 상태를 확인하세요.`
            : result.errors.length
              ? `업로드 실패 ${result.errors.length}건`
              : "업로드할 새 PDF/ZIP이 없습니다.",
        );
        setFlowStep(documents.length ? "ocr" : "upload");
        return;
      }
      setFlowStep("ocr");
      setNotice(
        `업로드 ${result.files.length}건 · 실패 ${result.errors.length} · 중복생략 ${skippedDuplicate}. OCR 자동 시작…`,
      );

      setBusy("pdf-ocr");
      const ocr = await onRunOcr();
      setPdfProgress((current) => ({
        ...current,
        phase: "done",
        ocrSuccess: ocr?.summary.success,
        ocrFailed: ocr?.summary.failed,
        ocrSkipped: ocr?.summary.skipped,
      }));
      setFlowStep("order");
      setNotice(
        `PDF/ZIP·OCR 완료 · 업로드 ${result.files.length} · OCR 성공 ${ocr?.summary.success ?? "—"} · 실패 ${ocr?.summary.failed ?? "—"}. 발주 엑셀을 올려 자동 매칭을 계속하세요.`,
      );
    } catch (processError) {
      setError(processError instanceof Error ? processError.message : "PDF/ZIP 처리 실패");
      setPdfProgress((current) => ({ ...current, phase: "done" }));
    } finally {
      setBusy(null);
    }
  }

  async function processOrderFile(file: File) {
    if (!isOrderExcel(file)) {
      setError("발주 파일은 XLSX/XLSM만 지원합니다.");
      return;
    }
    if (!isSupportedOrderExcel(file)) {
      setError("구형 .xls 는 지원하지 않습니다. Excel에서 .xlsx 로 저장 후 업로드하세요.");
      return;
    }

    setBusy("order-pipeline");
    setError("");
    setNotice("");
    setFlowStep("order");
    try {
      const formData = new FormData();
      formData.append("file", file);
      const upload = await fetch(`${apiBase}/api/orders`, { method: "POST", body: formData });
      if (!upload.ok) throw new Error(await responseMessage(upload));
      const order = (await upload.json()) as { order_id: string; filename: string; row_count: number };
      setActiveOrder(order);
      setFlowStep("match");
      setNotice(`발주 '${order.filename}' 저장 · 매칭·미송/교환·결과파일 자동 생성 중…`);

      const response = await fetch(`${apiBase}/api/receiving/auto-run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          order_id: order.order_id,
          document_ids: documents.map((doc) => doc.id),
          create_export: true,
        }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const result = (await response.json()) as PipelineResult;
      setPipeline(result);
      setFlowStep(result.summary.exception_count ? "review" : "export");

      const skipped = result.csv_skipped?.length ?? 0;
      setNotice(
        `자동 입고 완료 · 장끼연결 ${result.summary.janggi_linked_to_order ?? result.summary.auto_matched_order_rows ?? 0} · 입고 ${result.summary.receivable_lines ?? 0}` +
          (skipped ? ` · 규칙상 CSV 제외 ${skipped}` : "") +
          ` · 예외 ${(result.exceptions || []).filter((item) => item.kind === "ocr").length}. 결과 파일을 다운로드하세요.`,
      );

      const nextDrafts: Record<string, { quantity: string; color: string; size: string; row_type: string }> = {};
      for (const item of result.exceptions || []) {
        if (item.kind !== "ocr" || !item.document_id || !item.row_id) continue;
        nextDrafts[`${item.document_id}:${item.row_id}`] = {
          quantity: item.quantity == null ? "" : String(item.quantity),
          color: item.color ?? "",
          size: item.size ?? "",
          row_type: item.row_type && item.row_type !== "unknown" ? item.row_type : "sale",
        };
      }
      setDrafts(nextDrafts);
    } catch (pipelineError) {
      setError(pipelineError instanceof Error ? pipelineError.message : "자동 입고 처리 실패");
    } finally {
      setBusy(null);
    }
  }

  function onPdfInputChange(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? []);
    event.target.value = "";
    void processPdfFiles(files);
  }

  function onOrderInputChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) void processOrderFile(file);
  }

  function handleDragOver(kind: DropKind, event: DragEvent<HTMLElement>) {
    event.preventDefault();
    event.stopPropagation();
    setDragOver(kind);
  }

  function handleDragLeave(kind: DropKind, event: DragEvent<HTMLElement>) {
    event.preventDefault();
    event.stopPropagation();
    if (event.currentTarget.contains(event.relatedTarget as Node)) return;
    setDragOver((current) => (current === kind ? null : current));
  }

  function handleDrop(kind: DropKind, event: DragEvent<HTMLElement>) {
    event.preventDefault();
    event.stopPropagation();
    setDragOver(null);
    const files = Array.from(event.dataTransfer.files ?? []);
    if (!files.length) return;
    if (kind === "pdf") {
      void processPdfFiles(files);
      return;
    }
    if (files.length > 1) {
      setNotice("발주는 한 번에 하나의 파일만 처리합니다. 첫 번째 파일을 사용합니다.");
    }
    void processOrderFile(files[0]);
  }

  async function saveException(item: ExceptionItem, confirm: boolean) {
    if (!item.document_id || !item.row_id) return;
    const key = `${item.document_id}:${item.row_id}`;
    const draft = drafts[key];
    if (!draft) return;
    setBusy(`save:${key}`);
    setSaveNotice("");
    setError("");
    try {
      const quantity = draft.quantity.trim() === "" ? null : Number(draft.quantity);
      if (draft.quantity.trim() !== "" && !Number.isFinite(quantity)) {
        throw new Error("수량은 숫자여야 합니다.");
      }
      const response = await fetch(
        `${apiBase}/api/ocr/reviews/${item.document_id}/rows/${encodeURIComponent(item.row_id)}`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            fields: {
              product_name: item.product_name,
              color: draft.color || null,
              size: draft.size || null,
              quantity,
            },
            row_type: draft.row_type,
            confirm,
          }),
        },
      );
      if (!response.ok) throw new Error(await responseMessage(response));
      setSaveNotice(
        confirm
          ? "예외 행 확정·로컬 저장 완료. 같은 거래처·상품에 재사용됩니다."
          : "예외 수정값 로컬 저장 완료. 같은 거래처·상품에 재사용됩니다.",
      );

      if (activeOrder) {
        const rerun = await fetch(`${apiBase}/api/receiving/auto-run`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            order_id: activeOrder.order_id,
            document_ids: documents.map((doc) => doc.id),
            create_export: true,
          }),
        });
        if (rerun.ok) {
          const result = (await rerun.json()) as PipelineResult;
          setPipeline(result);
        }
      }
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "예외 저장 실패");
    } finally {
      setBusy(null);
    }
  }

  function downloadUrl(kind: string): string {
    if (!pipeline?.export_id) return "#";
    return `${apiBase}/api/receiving/exports/${pipeline.export_id}/${kind}`;
  }

  const summary = pipeline?.summary;
  const uploading = busy === "pdf-upload" || busy === "pdf-ocr" || busy === "order-pipeline";
  const ocrExceptions = (pipeline?.exceptions || []).filter((item) => item.kind === "ocr");
  const autoOcrCount = summary?.auto_confirmable_ocr ?? 0;
  const steps: Array<{ id: FlowStep; label: string }> = [
    { id: "upload", label: "PDF/ZIP" },
    { id: "ocr", label: "OCR" },
    { id: "order", label: "발주" },
    { id: "match", label: "매칭·계산" },
    { id: "export", label: "결과파일" },
    { id: "review", label: "예외" },
  ];
  const stepIndex = steps.findIndex((step) => step.id === flowStep);

  return (
    <section className="auto-receiving" aria-label="자동 입고 작업">
      <header className="auto-receiving-header">
        <div>
          <p className="eyebrow">AUTO RECEIVING</p>
          <h2>자동 입고</h2>
          <p className="ocr-review-subtitle">
            PDF → OCR → 발주 → 매칭·미송/교환 → 결과파일까지 자동으로 이어집니다. 예외만 확인하세요.
          </p>
        </div>
      </header>

      <ol className="flow-steps" aria-label="업무 단계">
        {steps.map((step, index) => (
          <li
            key={step.id}
            className={
              index < stepIndex ? "is-done" : index === stepIndex ? "is-current" : "is-wait"
            }
          >
            <span>{index + 1}</span>
            <strong>{step.label}</strong>
          </li>
        ))}
      </ol>

      <div className="dropzone-grid">
        <div
          className={`dropzone ${dragOver === "pdf" ? "is-dragover" : ""} ${busy?.startsWith("pdf") ? "is-busy" : ""}`}
          onClick={() => {
            if (!busy && !ocrBusy) pdfInput.current?.click();
          }}
          onDragEnter={(event) => handleDragOver("pdf", event)}
          onDragLeave={(event) => handleDragLeave("pdf", event)}
          onDragOver={(event) => handleDragOver("pdf", event)}
          onDrop={(event) => handleDrop("pdf", event)}
          role="button"
          tabIndex={0}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") pdfInput.current?.click();
          }}
        >
          <div className="dropzone-icon" aria-hidden="true">PDF</div>
          <strong>PDF 또는 ZIP 파일을 여기에 끌어다 놓으세요</strong>
          <p>여러 파일을 한 번에 업로드할 수 있습니다. 놓으면 OCR까지 자동 실행됩니다.</p>
          <button
            className="upload-button"
            disabled={busy !== null || ocrBusy}
            onClick={(event) => {
              event.stopPropagation();
              pdfInput.current?.click();
            }}
            type="button"
          >
            파일 선택
          </button>
          <input
            accept="application/pdf,.pdf,application/zip,.zip"
            hidden
            multiple
            onChange={onPdfInputChange}
            ref={pdfInput}
            type="file"
          />
          {pdfProgress.phase !== "idle" ? (
            <div className="dropzone-progress" aria-live="polite">
              <small>
                {pdfProgress.phase === "upload" && "업로드 중…"}
                {pdfProgress.phase === "ocr" && "OCR 자동 처리 중…"}
                {pdfProgress.phase === "done" && "처리 완료"}
              </small>
              <span>
                선택 {pdfProgress.selected} · 업로드 {pdfProgress.uploaded} · 실패 {pdfProgress.uploadFailed} · 중복생략{" "}
                {pdfProgress.skippedDuplicate}
                {pdfProgress.rejected ? ` · 형식거부 ${pdfProgress.rejected}` : ""}
              </span>
              {pdfProgress.phase === "done" && pdfProgress.ocrSuccess !== undefined ? (
                <span>
                  OCR 성공 {pdfProgress.ocrSuccess} · 실패 {pdfProgress.ocrFailed} · 건너뜀 {pdfProgress.ocrSkipped}
                </span>
              ) : null}
            </div>
          ) : null}
        </div>

        <div
          className={`dropzone ${dragOver === "order" ? "is-dragover" : ""} ${busy === "order-pipeline" ? "is-busy" : ""}`}
          onClick={() => {
            if (!busy && !ocrBusy) orderInput.current?.click();
          }}
          onDragEnter={(event) => handleDragOver("order", event)}
          onDragLeave={(event) => handleDragLeave("order", event)}
          onDragOver={(event) => handleDragOver("order", event)}
          onDrop={(event) => handleDrop("order", event)}
          role="button"
          tabIndex={0}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") orderInput.current?.click();
          }}
        >
          <div className="dropzone-icon" aria-hidden="true">XLS</div>
          <strong>발주 엑셀을 여기에 끌어다 놓으세요</strong>
          <p>놓으면 매칭·미송/교환 계산·결과 파일 생성까지 한 번에 실행됩니다.</p>
          <button
            className="upload-button"
            disabled={busy !== null || ocrBusy}
            onClick={(event) => {
              event.stopPropagation();
              orderInput.current?.click();
            }}
            type="button"
          >
            파일 선택
          </button>
          <input
            accept=".xlsx,.xlsm,.xls,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel"
            hidden
            onChange={onOrderInputChange}
            ref={orderInput}
            type="file"
          />
          {activeOrder ? (
            <div className="dropzone-progress">
              <small>현재 기준 발주</small>
              <span>
                {activeOrder.filename} · {activeOrder.row_count}행 · id {activeOrder.order_id.slice(0, 8)}…
              </span>
              <span>원본 발주는 덮어쓰지 않습니다. 새 파일은 별도 기준으로 다시 계산합니다.</span>
            </div>
          ) : null}
        </div>
      </div>

      {uploading ? (
        <p className="upload-inline-status">처리 중 — 화면을 막지 않습니다. 아래 상태를 계속 확인할 수 있습니다.</p>
      ) : null}

      <div className="analysis-stats" aria-label="진행 상태">
        <div><small>PDF</small><strong>{documents.length}</strong></div>
        <div><small>OCR 성공</small><strong>{ocrStatus?.summary.success ?? 0}</strong></div>
        <div><small>자동 확정</small><strong>{autoOcrCount || "—"}</strong></div>
        <div><small>장끼→발주 연결</small><strong>{summary?.janggi_linked_to_order ?? summary?.auto_matched_order_rows ?? "—"}</strong></div>
        <div><small>자동 입고</small><strong>{summary?.receivable_lines ?? "—"}</strong></div>
        <div className="needs-review"><small>예외 검수</small><strong>{ocrExceptions.length || summary?.exception_review_lines || summary?.exception_count || 0}</strong></div>
      </div>

      {documents.length ? (
        <div className="upload-file-status" aria-label="업로드된 PDF 상태">
          <h4>업로드 파일 · OCR 상태</h4>
          <ul>
            {documents.slice(0, 40).map((doc) => (
              <li key={doc.id}>
                <span>{doc.filename}</span>
                <small>{ocrStatusLabel(doc.filename)}</small>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {error ? <p className="analysis-error" role="alert">{error}</p> : null}
      {notice ? <p className="analysis-notice">{notice}</p> : null}
      {saveNotice ? <p className="analysis-notice">{saveNotice}</p> : null}

      {summary ? (
        <div className="auto-result-grid">
          <div><small>장끼 상품 행</small><strong>{summary.janggi_product_rows ?? summary.ocr_product_rows ?? 0}</strong></div>
          <div><small>장끼 사용 가능</small><strong>{summary.janggi_usable_rows ?? summary.usable_ocr ?? 0}</strong></div>
          <div><small>장끼→발주 연결</small><strong>{summary.janggi_linked_to_order ?? summary.auto_matched_order_rows ?? 0}</strong></div>
          <div><small>연결률</small><strong>{summary.janggi_order_link_rate != null ? `${Math.round(summary.janggi_order_link_rate * 100)}%` : "—"}</strong></div>
          <div><small>자동 입고률</small><strong>{summary.auto_receive_rate != null ? `${Math.round(summary.auto_receive_rate * 100)}%` : "—"}</strong></div>
          <div><small>예외 검수율</small><strong>{summary.exception_review_rate != null ? `${Math.round(summary.exception_review_rate * 100)}%` : "—"}</strong></div>
          <div><small>입고 수량 합</small><strong>{summary.received_qty_total ?? 0}</strong></div>
          <div><small>미송 합</small><strong>{summary.missing_qty_total ?? 0}</strong></div>
          <div><small>교환 건수</small><strong>{summary.exchange_count ?? 0}</strong></div>
          <div><small>발주만 있는 행</small><strong>{summary.order_rows_not_in_janggi ?? summary.unmatched_order_rows ?? 0}</strong></div>
        </div>
      ) : null}

      {summary && autoOcrCount > 0 ? (
        <p className="auto-summary-note">
          정상 자동 처리 {autoOcrCount}건은 기본 화면에서 숨기고 요약만 표시합니다. 예외만 아래에서 확인하세요.
        </p>
      ) : null}

      {pipeline?.csv_skipped && pipeline.csv_skipped.length > 0 ? (
        <div className="csv-skip-panel" aria-label="CSV 제외 사유">
          <h4>자동 매칭됐지만 CSV 미반영 ({pipeline.csv_skipped.length})</h4>
          <ul>
            {pipeline.csv_skipped.map((item, index) => (
              <li key={`${item.supplier}-${item.product_name}-${index}`}>
                <strong>
                  {item.supplier} · {item.product_name} {item.option ? `/ ${item.option}` : ""}
                </strong>
                <small>{item.process_status}</small>
                <span>
                  {(item.reasons || [])
                    .map(reasonLabel)
                    .filter((reason) => !reason.startsWith("auto_match"))
                    .join(" · ") || "업무 규칙상 보류"}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="exception-panel" aria-label="예외 검수">
        <div className="exception-panel-header">
          <h4>예외 검수</h4>
          <small>수량 없음 등 자동 불가 행만 표시 · 수정값은 로컬 저장 후 동일 거래처·상품에 재사용</small>
        </div>
        {ocrExceptions.length === 0 ? (
          <p className="exception-empty">현재 검수할 OCR 예외가 없습니다.</p>
        ) : (
          <ul className="exception-list">
            {ocrExceptions.map((item) => {
              const key = `${item.document_id}:${item.row_id}`;
              const draft = drafts[key] || {
                quantity: "",
                color: "",
                size: "",
                row_type: "sale",
              };
              return (
                <li key={key}>
                  <div className="exception-meta">
                    <strong>
                      {item.supplier || item.filename} · {item.product_name || "(상품명 없음)"}
                    </strong>
                    <small>{item.filename}</small>
                    <span>{(item.raw_texts || []).filter(Boolean).join(" | ")}</span>
                  </div>
                  <div className="exception-fields">
                    <label>
                      수량
                      <input
                        value={draft.quantity}
                        onChange={(event) =>
                          setDrafts((current) => ({
                            ...current,
                            [key]: { ...draft, quantity: event.target.value },
                          }))
                        }
                        inputMode="numeric"
                      />
                    </label>
                    <label>
                      색상
                      <input
                        value={draft.color}
                        onChange={(event) =>
                          setDrafts((current) => ({
                            ...current,
                            [key]: { ...draft, color: event.target.value },
                          }))
                        }
                      />
                    </label>
                    <label>
                      사이즈
                      <input
                        value={draft.size}
                        onChange={(event) =>
                          setDrafts((current) => ({
                            ...current,
                            [key]: { ...draft, size: event.target.value },
                          }))
                        }
                      />
                    </label>
                    <label>
                      유형
                      <select
                        value={draft.row_type}
                        onChange={(event) =>
                          setDrafts((current) => ({
                            ...current,
                            [key]: { ...draft, row_type: event.target.value },
                          }))
                        }
                      >
                        <option value="sale">판매</option>
                        <option value="return">반품</option>
                        <option value="exchange">교환</option>
                      </select>
                    </label>
                  </div>
                  <div className="exception-actions">
                    <button
                      className="upload-button"
                      disabled={busy !== null}
                      onClick={() => void saveException(item, false)}
                      type="button"
                    >
                      저장
                    </button>
                    <button
                      className="apply-button"
                      disabled={busy !== null}
                      onClick={() => void saveException(item, true)}
                      type="button"
                    >
                      확정 후 재계산
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {pipeline?.export_id ? (
        <div className="receiving-exports">
          <h4>결과 파일 다운로드</h4>
          <div className="receiving-export-links">
            <a href={downloadUrl("receiving_csv")}>{`입고엑셀${exportDateStamp()}.csv`}</a>
            <a href={downloadUrl("complete_xlsx")}>{`완료엑셀${exportDateStamp()}.xlsx`}</a>
            <a href={downloadUrl("summary_json")}>처리결과요약.json</a>
          </div>
        </div>
      ) : null}
    </section>
  );
}
