"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { ChangeEvent, DragEvent } from "react";
import { createPortal } from "react-dom";
import { exportDateStamp, exportDownloadUrl, responseMessage, todayLabel } from "../lib/api";
import { shouldStartNewWorkSession, type WorkSessionCounts } from "../lib/workSessionUpload";
import { TOPBAR_SLOT_ID } from "./AppShell";
import { CheckCircleIcon, CloudUploadIcon, DownloadIcon, FileIcon, FolderIcon } from "./Icons";
import OrderDeskWorkbench, {
  DESK_KPI_FILTER_LABEL,
  type DeskKpiFilter,
  type DeskLiveStats,
} from "./OrderDeskWorkbench";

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
    supplier_display_name?: string;
    item_count?: number | null;
  }>;
};

type PipelineSummary = {
  ocr_box_total?: number;
  product_candidate_rows?: number;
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
  janggi_link_review_required?: number;
  janggi_unlinked?: number;
  janggi_order_link_rate?: number | null;
  janggi_extract_rate?: number | null;
  janggi_qty_extract_rate?: number | null;
  janggi_qty_extracted?: number;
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
};

export type ExceptionItem = {
  kind: "ocr" | "receiving" | "match";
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
  reasons?: string[];
  process_status?: string;
  review_required?: boolean;
  status?: string;
  order_product_name?: string | null;
  candidate_order_rows?: Array<Record<string, unknown>>;
};

type DocumentStat = {
  document_id?: string;
  filename?: string;
  ocr_box_count?: number | null;
  product_candidate_count?: number;
  usable_row_count?: number;
};

type PipelineResult = {
  pipeline_id: string;
  match_run_id: string;
  receiving_run_id: string;
  document_ids?: string[];
  export_id?: string | null;
  summary: PipelineSummary;
  export?: { export_id: string } | null;
  csv_skipped?: CsvSkipped[];
  exceptions?: ExceptionItem[];
  document_stats?: DocumentStat[];
  receiving?: {
    lines?: Array<{
      supplier?: string;
      include_in_receiving_csv?: boolean;
      review_required?: boolean;
      received_qty?: number | null;
      process_status?: string;
      source?: string;
      product_name?: string | null;
    }>;
  };
};

type UploadResult = {
  files: PdfDocument[];
  errors: { filename: string; message: string }[];
  duplicates?: { filename: string; message: string; existing_id?: string }[];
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
  onRunOcr: (documentIds?: string[]) => Promise<OcrBatchResult | void>;
  onRetryOcr: (documentId: string) => Promise<void>;
  ocrBusy: boolean;
  pipeline: PipelineResult | null;
  onPipelineChange: (pipeline: PipelineResult | null) => void;
  activeOrder: { order_id: string; filename: string; row_count: number } | null;
  onActiveOrderChange: (order: { order_id: string; filename: string; row_count: number } | null) => void;
  onOpenReview: (
    target: { documentId: string; filename: string; rowId?: string },
    queue?: Array<{ documentId: string; filename: string; rowId?: string }>,
  ) => void;
  onOpenTestReset?: () => void;
  /** Clear UI work state after backend test-reset (documents/order/pipeline). */
  onClearWorkSession?: () => Promise<void> | void;
  sessionInfo?: {
    mode: string;
    active: boolean;
    learning?: { option_rules?: number; supplier_alias_entries?: number; product_field_entries?: number };
    temp_counts?: Record<string, number>;
  } | null;
  sessionBootNotice?: string;
};

type DropKind = "pdf" | "order" | "mixed";

function isPdfOrZip(file: File): boolean {
  const name = file.name.toLowerCase();
  return name.endsWith(".pdf") || name.endsWith(".zip");
}

function isSupportedOrderExcel(file: File): boolean {
  const name = file.name.toLowerCase();
  return name.endsWith(".xlsx") || name.endsWith(".xlsm");
}

function splitDroppedFiles(files: File[]) {
  return {
    pdfs: files.filter(isPdfOrZip),
    orders: files.filter(isSupportedOrderExcel),
    rejected: files.filter((file) => !isPdfOrZip(file) && !isSupportedOrderExcel(file)),
  };
}

export default function ReceivingWorkbench({
  apiBase,
  documents,
  ocrStatus,
  onRefreshOcr,
  onUploadPdfs,
  onRunOcr,
  onRetryOcr: _onRetryOcr,
  ocrBusy,
  pipeline,
  onPipelineChange,
  activeOrder,
  onActiveOrderChange,
  onOpenReview: _onOpenReview,
  onOpenTestReset,
  onClearWorkSession,
  sessionInfo: _sessionInfo,
  sessionBootNotice: _sessionBootNotice,
}: Props) {
  const pdfInput = useRef<HTMLInputElement>(null);
  const orderInput = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [dragOver, setDragOver] = useState<DropKind | null>(null);
  const [showDownloads, setShowDownloads] = useState(false);
  const [deskReceivedTotal, setDeskReceivedTotal] = useState<number | null>(null);
  const [today, setToday] = useState("");
  const [topbarSlot, setTopbarSlot] = useState<HTMLElement | null>(null);
  const [deskLive, setDeskLive] = useState<DeskLiveStats | null>(null);
  const [kpiFilter, setKpiFilter] = useState<DeskKpiFilter | null>(null);
  const [ocrDetailOpen, setOcrDetailOpen] = useState(false);
  const [pdfProgress, setPdfProgress] = useState<{
    phase: "idle" | "upload" | "ocr" | "done";
    selected: number;
    uploaded: number;
    uploadFailed: number;
    skippedDuplicate: number;
    ocrSuccess?: number;
    ocrFailed?: number;
  }>({ phase: "idle", selected: 0, uploaded: 0, uploadFailed: 0, skippedDuplicate: 0 });

  useEffect(() => {
    setToday(todayLabel(new Date()));
    setTopbarSlot(document.getElementById(TOPBAR_SLOT_ID));
  }, []);

  useEffect(() => {
    void onRefreshOcr();
  }, [documents.length]);

  const summary = pipeline?.summary;
  const exportId = pipeline?.export_id || pipeline?.export?.export_id || null;
  const exceptions = useMemo(
    () => (pipeline?.exceptions || []).filter((item) => item.review_required !== false),
    [pipeline],
  );
  // Server already dedupes by row identity; show all open exception kinds (match/ocr/receiving).
  const ocrExceptions = exceptions;
  const misongSkipped = (pipeline?.csv_skipped || []).filter((item) =>
    (item.process_status || "").includes("misong") ||
    (item.reasons || []).some((reason) => reason.includes("misong")),
  );
  const ocrBoxTotalFromStatus = useMemo(() => {
    const docs = ocrStatus?.documents || [];
    if (!docs.length) return null;
    let total = 0;
    let any = false;
    for (const item of docs) {
      if (typeof item.item_count === "number") {
        total += item.item_count;
        any = true;
      }
    }
    return any ? total : null;
  }, [ocrStatus]);

  async function readWorkSessionCounts(): Promise<WorkSessionCounts> {
    if (!apiBase) throw new Error("API 서버가 연결되지 않았습니다.");
    const response = await fetch(`${apiBase}/api/system/session`);
    if (!response.ok) throw new Error(await responseMessage(response));
    const payload = (await response.json()) as { temp_counts?: Partial<WorkSessionCounts> };
    return {
      orders: Number(payload.temp_counts?.orders || 0),
      pdfs: Number(payload.temp_counts?.pdfs || 0),
      pipelines: Number(payload.temp_counts?.pipelines || 0),
    };
  }

  async function beginFreshWorkSession() {
    if (!apiBase) throw new Error("API 서버가 연결되지 않았습니다.");
    // 이전 작업의 완료 배너·총 입고수량이 새 작업에 남지 않게 한다.
    setShowDownloads(false);
    setDeskReceivedTotal(null);
    // Screen state can be empty while Agent storage still holds the previous job.
    const counts = await readWorkSessionCounts();
    const hasPriorWork =
      counts.orders > 0 ||
      counts.pdfs > 0 ||
      counts.pipelines > 0 ||
      documents.length > 0 ||
      Boolean(activeOrder) ||
      Boolean(pipeline);
    if (!hasPriorWork) {
      await onClearWorkSession?.();
      return;
    }
    setNotice("이전 장끼·발주 작업을 지우고 새 작업으로 시작합니다…");
    const response = await fetch(`${apiBase}/api/system/test-reset`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm: true }),
    });
    if (!response.ok) throw new Error(await responseMessage(response));
    const reset = (await response.json()) as { ok?: boolean; failures?: unknown[] };
    if (reset.ok === false) {
      throw new Error("이전 작업 데이터를 지우지 못했습니다. 초기화 후 다시 올려 주세요.");
    }
    await onClearWorkSession?.();
  }

  async function maybeStartNewWork(kind: {
    uploadingOrder: boolean;
    uploadingJanggi: boolean;
  }): Promise<boolean> {
    const counts = await readWorkSessionCounts();
    if (shouldStartNewWorkSession({ ...kind, counts })) {
      await beginFreshWorkSession();
      return true;
    }
    return false;
  }

  async function processPdfFiles(
    files: File[],
    options?: { skipReset?: boolean },
  ): Promise<string[]> {
    if (!files.length) return [];
    setError("");
    setNotice("");
    const rejected = files.filter((file) => !isPdfOrZip(file));
    const candidates = files.filter((file) => isPdfOrZip(file));

    if (rejected.length) {
      setError(`지원하지 않는 파일 ${rejected.length}개 (PDF/ZIP만 가능)`);
    }
    if (!candidates.length) {
      setPdfProgress({
        phase: "done",
        selected: files.length,
        uploaded: 0,
        uploadFailed: 0,
        skippedDuplicate: 0,
      });
      setNotice("업로드할 새 파일이 없습니다.");
      return [];
    }

    setBusy("session-reset");
    setPdfProgress({
      phase: "upload",
      selected: files.length,
      uploaded: 0,
      uploadFailed: 0,
      skippedDuplicate: 0,
    });
    let startedNew = false;
    try {
      if (!options?.skipReset) {
        startedNew = await maybeStartNewWork({
          uploadingOrder: false,
          uploadingJanggi: true,
        });
      }
      setBusy("pdf-upload");
      const result = (await onUploadPdfs(candidates)) || { files: [], errors: [], duplicates: [] };
      const skippedDuplicate = result.duplicates?.length || 0;
      const newIds = result.files.map((doc) => doc.id);
      const duplicateIds = (result.duplicates || [])
        .map((item) => String(item.existing_id || "").trim())
        .filter(Boolean);
      const sessionIds = [...new Set([...newIds, ...duplicateIds])];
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
            ? `중복 ${skippedDuplicate}건은 기존 장끼로 이어서 사용합니다.`
            : result.errors.length
              ? `업로드 실패 ${result.errors.length}건`
              : "업로드할 새 파일이 없습니다.",
        );
        if (activeOrder && !startedNew && !options?.skipReset) {
          const listed = await fetch(`${apiBase}/api/pdfs`);
          if (!listed.ok) throw new Error(await responseMessage(listed));
          const currentDocs = (await listed.json()) as PdfDocument[];
          await runPipelineForOrder(
            activeOrder,
            currentDocs.map((doc) => doc.id),
          );
        }
        return sessionIds;
      }
      setBusy("pdf-ocr");
      const ocr = await onRunOcr(newIds);
      setPdfProgress((current) => ({
        ...current,
        phase: "done",
        ocrSuccess: ocr?.summary.success,
        ocrFailed: ocr?.summary.failed,
      }));
      const dupNote = skippedDuplicate ? ` · 중복생략 ${skippedDuplicate}` : "";
      setNotice(
        `장끼 업로드 ${result.files.length} · OCR 성공 ${ocr?.summary.success ?? "—"} · 실패 ${ocr?.summary.failed ?? "—"}${dupNote}`,
      );
      if (activeOrder && !startedNew && !options?.skipReset) {
        const listed = await fetch(`${apiBase}/api/pdfs`);
        if (!listed.ok) throw new Error(await responseMessage(listed));
        const currentDocs = (await listed.json()) as PdfDocument[];
        await runPipelineForOrder(
          activeOrder,
          currentDocs.map((doc) => doc.id),
        );
      }
      return sessionIds;
    } catch (processError) {
      setError(processError instanceof Error ? processError.message : "장끼 처리 실패");
      setPdfProgress((current) => ({ ...current, phase: "done" }));
      return [];
    } finally {
      setBusy(null);
    }
  }

  async function runPipelineForOrder(
    order: {
      order_id: string;
      filename: string;
      row_count: number;
    },
    documentIds?: string[],
  ) {
    setBusy("order-pipeline");
    setError("");
    setDeskReceivedTotal(null);
    setNotice(`발주 '${order.filename}' · 장끼 연결·입고 계산 중…`);
    try {
      // Explicit list from a fresh upload. Re-run stays on this pipeline's 장끼.
      const ids =
        documentIds !== undefined
          ? documentIds
          : pipeline?.document_ids?.length
            ? pipeline.document_ids
            : documents.map((doc) => doc.id);
      const response = await fetch(`${apiBase}/api/receiving/auto-run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          order_id: order.order_id,
          document_ids: ids,
          create_export: true,
        }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const result = (await response.json()) as PipelineResult;
      onPipelineChange(result);
      setNotice(
        `처리 완료 · 후보 ${result.summary.product_candidate_rows ?? result.summary.janggi_product_rows ?? 0} · 유효 ${result.summary.janggi_usable_rows ?? result.summary.usable_ocr ?? 0} · 연결 ${result.summary.janggi_linked_to_order ?? result.summary.auto_matched_order_rows ?? 0} · 검수 ${result.summary.janggi_link_review_required ?? result.summary.match_review_required ?? 0}`,
      );
    } catch (pipelineError) {
      setError(pipelineError instanceof Error ? pipelineError.message : "자동 입고 처리 실패");
    } finally {
      setBusy(null);
    }
  }

  async function processOrderFile(
    file: File,
    documentIds?: string[],
    options?: { skipReset?: boolean },
  ) {
    if (!isSupportedOrderExcel(file)) {
      setError("발주 파일은 .xlsx / .xlsm 만 지원합니다. 원본은 수정되지 않습니다.");
      return;
    }
    setBusy("session-reset");
    setError("");
    setNotice("");
    try {
      if (!options?.skipReset) {
        await maybeStartNewWork({ uploadingOrder: true, uploadingJanggi: false });
      }
      setBusy("order-pipeline");
      const formData = new FormData();
      formData.append("file", file);
      const upload = await fetch(`${apiBase}/api/orders`, { method: "POST", body: formData });
      if (!upload.ok) throw new Error(await responseMessage(upload));
      const order = (await upload.json()) as { order_id: string; filename: string; row_count: number };
      onActiveOrderChange(order);
      if (documentIds !== undefined) {
        await runPipelineForOrder(order, documentIds);
      } else {
        const listed = await fetch(`${apiBase}/api/pdfs`);
        if (!listed.ok) throw new Error(await responseMessage(listed));
        const currentDocs = (await listed.json()) as PdfDocument[];
        await runPipelineForOrder(
          order,
          currentDocs.map((doc) => doc.id),
        );
      }
    } catch (pipelineError) {
      setError(pipelineError instanceof Error ? pipelineError.message : "자동 입고 처리 실패");
      setBusy(null);
    }
  }

  async function processMixedFiles(files: File[]) {
    const { pdfs, orders, rejected } = splitDroppedFiles(files);
    if (rejected.length) {
      setError(`지원하지 않는 파일 ${rejected.length}개 (PDF/ZIP · xlsx/xlsm만 가능)`);
    }
    if (!pdfs.length && !orders.length) {
      setNotice("업로드할 PDF/ZIP 또는 발주 엑셀이 없습니다.");
      return;
    }
    let startedNew = false;
    try {
      setBusy("session-reset");
      startedNew = await maybeStartNewWork({
        uploadingOrder: orders.length > 0,
        uploadingJanggi: pdfs.length > 0,
      });
    } catch (resetError) {
      setError(resetError instanceof Error ? resetError.message : "이전 작업 초기화 실패");
      setBusy(null);
      return;
    }
    let docIds: string[] = [];
    if (pdfs.length) {
      docIds = await processPdfFiles(pdfs, { skipReset: true });
    }
    if (orders.length) {
      await processOrderFile(orders[0], docIds, { skipReset: true });
      if (orders.length > 1) {
        setNotice((prev) => `${prev ? `${prev} · ` : ""}발주 엑셀은 첫 파일만 사용 (${orders[0].name})`);
      }
    } else if (pdfs.length && activeOrder && !startedNew && apiBase) {
      const listed = await fetch(`${apiBase}/api/pdfs`);
      if (listed.ok) {
        const currentDocs = (await listed.json()) as PdfDocument[];
        await runPipelineForOrder(
          activeOrder,
          currentDocs.map((doc) => doc.id),
        );
      }
    }
  }

  function handleDrop(kind: DropKind, event: DragEvent<HTMLElement>) {
    event.preventDefault();
    event.stopPropagation();
    setDragOver(null);
    const files = Array.from(event.dataTransfer.files ?? []);
    if (!files.length) return;
    const { pdfs, orders } = splitDroppedFiles(files);
    // Either zone (or mixed) may receive Excel + ZIP together — auto-route.
    if (pdfs.length && orders.length) {
      void processMixedFiles(files);
      return;
    }
    if (kind === "pdf" || (kind === "mixed" && pdfs.length)) {
      void processPdfFiles(pdfs.length ? pdfs : files);
      return;
    }
    if (orders.length) {
      void processOrderFile(orders[0]);
      return;
    }
    if (kind === "order") {
      void processOrderFile(files[0]);
      return;
    }
    void processMixedFiles(files);
  }

  async function rebuildExportAndShowDownloads(): Promise<string | null> {
    const pipelineId = pipeline?.pipeline_id;
    if (!pipelineId) {
      setError("내보낼 파이프라인이 없습니다. 발주·장끼를 먼저 처리하세요.");
      return null;
    }
    setBusy("order-pipeline");
    setError("");
    setNotice("엑셀 수정분을 반영해 결과 파일을 다시 만드는 중…");
    try {
      const refresh = await fetch(
        `${apiBase}/api/receiving/pipelines/${pipelineId}/refresh?rematch=false`,
        { method: "POST" },
      );
      if (!refresh.ok) throw new Error(await responseMessage(refresh));
      const refreshed = (await refresh.json()) as { pipeline?: PipelineResult } & PipelineResult;
      const nextPipe = (refreshed.pipeline || refreshed) as PipelineResult;
      const receivingRunId = nextPipe.receiving_run_id;
      if (!receivingRunId) throw new Error("입고 실행 ID가 없습니다.");
      const response = await fetch(`${apiBase}/api/receiving/export`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ receiving_run_id: receivingRunId }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = (await response.json()) as {
        export_id?: string;
        export?: { export_id?: string };
        summary?: { desk_received_qty_total?: number };
        complete_workbook?: { received_qty_total?: number };
      };
      const id = String(data.export_id || data.export?.export_id || "");
      const total = data.summary?.desk_received_qty_total ?? data.complete_workbook?.received_qty_total;
      setDeskReceivedTotal(typeof total === "number" ? total : null);
      onPipelineChange({
        ...nextPipe,
        export_id: id || nextPipe.export_id,
        export: id ? { export_id: id } : nextPipe.export,
      });
      setShowDownloads(true);
      // 안내는 완료 배너가 대신한다.
      setNotice("");
      return id || null;
    } catch (exportError) {
      setError(exportError instanceof Error ? exportError.message : "결과 파일 생성 실패");
      return null;
    } finally {
      setBusy(null);
    }
  }

  async function downloadFreshExport(kind: "receiving_csv" | "complete_xlsx") {
    const id = await rebuildExportAndShowDownloads();
    if (!id) return;
    window.location.href = exportDownloadUrl(apiBase, id, kind);
  }

  const candidateRows = Number(
    summary?.product_candidate_rows ?? summary?.janggi_product_rows ?? summary?.ocr_product_rows ?? 0,
  );
  const usableRows = Number(summary?.janggi_usable_rows ?? summary?.usable_ocr ?? 0);
  const linkedRows = Number(
    summary?.janggi_linked_to_order ?? summary?.auto_matched_order_rows ?? 0,
  );
  const pipelineUnlinked =
    summary != null
      ? Number(summary.janggi_unlinked ?? Math.max(usableRows - linkedRows - Number(summary.janggi_link_review_required || 0), 0))
      : undefined;
  const matchReviewRows = Number(
    summary?.janggi_link_review_required ?? summary?.match_review_required ?? 0,
  );
  // Prefer live desk counts so 검수완료/연결 반영이 KPI에 바로 줄어든다.
  const unlinkedRows = deskLive?.unlinked ?? pipelineUnlinked;
  const reviewNeeded =
    deskLive?.reviewNeeded ?? (summary != null ? ocrExceptions.length : undefined);
  const linkedDisplay = deskLive?.linked ?? linkedRows;
  async function resetWorkNow() {
    if (busy || ocrBusy) return;
    setBusy("session-reset");
    setError("");
    setNotice("작업 데이터를 초기화하는 중…");
    try {
      const response = await fetch(`${apiBase}/api/system/test-reset`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirm: true }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      await onClearWorkSession?.();
      setPdfProgress({
        phase: "idle",
        selected: 0,
        uploaded: 0,
        uploadFailed: 0,
        skippedDuplicate: 0,
      });
      setShowDownloads(false);
      setDeskReceivedTotal(null);
      setKpiFilter(null);
      setOcrDetailOpen(false);
      setNotice("초기화 완료");
    } catch (resetError) {
      setError(resetError instanceof Error ? resetError.message : "초기화 실패");
    } finally {
      setBusy(null);
    }
  }

  const ocrKpi = [
    {
      label: "OCR 박스",
      value: summary?.ocr_box_total ?? ocrBoxTotalFromStatus,
    },
    {
      label: "상품 후보",
      value: summary ? candidateRows : undefined,
    },
    {
      label: "유효 상품 행",
      value: summary ? usableRows : undefined,
    },
  ];

  const kpi: Array<{
    id: DeskKpiFilter;
    label: string;
    value: number | null | undefined;
    tone: string;
  }> = [
    {
      id: "linked",
      label: DESK_KPI_FILTER_LABEL.linked,
      value: linkedDisplay,
      tone: "green",
    },
    {
      id: "unlinked",
      label: DESK_KPI_FILTER_LABEL.unlinked,
      value: unlinkedRows,
      tone: "amber",
    },
    {
      id: "review",
      label: DESK_KPI_FILTER_LABEL.review,
      value: reviewNeeded,
      tone: "amber",
    },
    {
      id: "received",
      label: DESK_KPI_FILTER_LABEL.received,
      value: deskLive?.receivedDone ?? summary?.receivable_lines,
      tone: "teal",
    },
    {
      id: "misong",
      label: DESK_KPI_FILTER_LABEL.misong,
      value: deskLive?.misongDone ?? (summary ? misongSkipped.length : undefined),
      tone: "gray",
    },
    {
      id: "exchange",
      label: DESK_KPI_FILTER_LABEL.exchange,
      // Same count as the orange 교환 처리 strip (desk_status === 교환).
      value: deskLive?.exchangeProcess ?? summary?.exchange_count,
      tone: "red",
    },
  ];

  const uploading =
    busy === "session-reset" ||
    busy === "pdf-upload" ||
    busy === "pdf-ocr" ||
    busy === "order-pipeline" ||
    ocrBusy;
  const busyLabel =
    busy === "session-reset"
      ? "이전 작업 정리 중…"
      : busy === "pdf-upload"
        ? "장끼 업로드 중…"
        : busy === "pdf-ocr" || ocrBusy
          ? "OCR 인식 중…"
          : busy === "order-pipeline"
            ? "발주 매칭·입고 계산 중…"
            : busy
              ? "처리 중…"
              : "";

  return (
    <section className="wb" aria-label="입고 작업대">
      {uploading ? (
        <div className="wb-loading-overlay" role="status" aria-live="polite" aria-busy="true">
          <div className="wb-loading-card">
            <div className="wb-spinner" aria-hidden="true" />
            <strong>{busyLabel || "처리 중…"}</strong>
            <span>완료될 때까지 이 창을 유지하세요</span>
          </div>
        </div>
      ) : null}
      {topbarSlot
        ? createPortal(
            <button
              type="button"
              className="wb-danger-btn"
              onClick={() => void resetWorkNow()}
              disabled={busy !== null || ocrBusy}
              title="장끼·발주·파이프라인 작업 데이터를 바로 초기화합니다 (학습 데이터는 유지)"
            >
              초기화
            </button>,
            topbarSlot,
          )
        : null}

      <div
        className={`wb-upload ${dragOver === "mixed" ? "is-dragover" : ""} ${busy ? "is-busy" : ""}`}
        onDragEnter={(event) => {
          event.preventDefault();
          setDragOver("mixed");
        }}
        onDragLeave={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node)) setDragOver(null);
        }}
        onDragOver={(event) => event.preventDefault()}
        onDrop={(event) => handleDrop("mixed", event)}
      >
        <div className="wb-upload-row">
          <div className="wb-upload-zone">
            <div className="wb-upload-title">
              <CloudUploadIcon />
              <strong>장끼 ZIP/PDF · 발주 엑셀 여기에 끌어다 놓기</strong>
            </div>
            <span>드래그 앤 드롭 또는 파일 선택</span>
          </div>
          <div className="wb-upload-side">
            <div className="wb-upload-actions">
              <button
                type="button"
                className="wb-btn wb-btn-secondary"
                disabled={busy !== null || ocrBusy}
                onClick={() => pdfInput.current?.click()}
              >
                <FolderIcon />
                장끼 선택
              </button>
              <button
                type="button"
                className="wb-btn wb-btn-secondary"
                disabled={busy !== null || ocrBusy}
                onClick={() => orderInput.current?.click()}
              >
                <FileIcon />
                발주 엑셀 선택
              </button>
              <button
                type="button"
                className="wb-btn wb-btn-primary"
                disabled={!pipeline?.pipeline_id || busy !== null}
                onClick={() => void rebuildExportAndShowDownloads()}
              >
                <DownloadIcon />
                결과 파일 다운로드
              </button>
            </div>
            {pdfProgress.phase === "done" || activeOrder ? (
              <div className="wb-upload-meta">
                {pdfProgress.phase === "done" ? (
                  <span
                    className={`wb-progress ${(pdfProgress.ocrFailed ?? 0) > 0 || pdfProgress.uploadFailed > 0 ? "is-fail" : "is-ok"}`}
                    aria-live="polite"
                  >
                    {(pdfProgress.ocrFailed ?? 0) > 0 || pdfProgress.uploadFailed > 0
                      ? `실패 · 업로드 실패 ${pdfProgress.uploadFailed} · OCR 실패 ${pdfProgress.ocrFailed ?? 0}`
                      : `성공 · 업로드 ${pdfProgress.uploaded} · OCR ${pdfProgress.ocrSuccess ?? "—"}`}
                  </span>
                ) : null}
                {activeOrder ? (
                  <span className="wb-progress">
                    발주 {activeOrder.filename} · 기준 행 {activeOrder.row_count}
                    <button
                      type="button"
                      className="wb-chip-btn"
                      disabled={busy !== null || ocrBusy || documents.length === 0}
                      onClick={() => void runPipelineForOrder(activeOrder)}
                      title="현재 장끼 OCR과 발주를 다시 연결합니다"
                    >
                      다시 매칭
                    </button>
                  </span>
                ) : null}
              </div>
            ) : null}
          </div>
        </div>
        <input
          accept="application/pdf,.pdf,application/zip,.zip,.xlsx,.xlsm,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
          hidden
          multiple
          onChange={(event: ChangeEvent<HTMLInputElement>) => {
            const files = Array.from(event.target.files ?? []);
            event.target.value = "";
            void processMixedFiles(files);
          }}
          ref={pdfInput}
          type="file"
        />
        <input
          accept=".xlsx,.xlsm,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
          hidden
          onChange={(event: ChangeEvent<HTMLInputElement>) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (file) void processOrderFile(file);
          }}
          ref={orderInput}
          type="file"
        />
        {showDownloads && exportId ? (
          <div className="wb-result-banner">
            <p>
              <CheckCircleIcon />
              <span>
                결과 파일 준비 완료
                {deskReceivedTotal != null ? ` · 총 입고수량: ${deskReceivedTotal}개` : ""}
              </span>
            </p>
            <div className="wb-result-actions">
              <button type="button" disabled={busy !== null} onClick={() => void downloadFreshExport("receiving_csv")}>
                <DownloadIcon />
                {`입고엑셀${exportDateStamp()}.csv`} (쉼표로 분리)
              </button>
              <button type="button" disabled={busy !== null} onClick={() => void downloadFreshExport("complete_xlsx")}>
                <DownloadIcon />
                {`완료엑셀${exportDateStamp()}.xlsx`}
              </button>
            </div>
          </div>
        ) : null}
      </div>

      {uploading ? <p className="wb-inline-status">{busyLabel || "처리 중…"}</p> : null}
      {error ? (
        <p className="wb-alert is-error" role="alert">
          {error}
        </p>
      ) : null}
      {notice && !uploading ? <p className="wb-alert is-info">{notice}</p> : null}

      <div className="wb-kpi-bar">
        <div className="wb-kpi-grid" aria-label="장끼 중심 현황">
          {kpi.map((item) => {
            const empty = item.value == null || item.value === 0;
            const active = kpiFilter === item.id;
            return (
              <button
                key={item.id}
                type="button"
                className={`wb-kpi tone-${item.tone}${active ? " is-active" : ""}${empty ? " is-empty" : ""}`}
                aria-pressed={active}
                disabled={empty}
                onClick={() => setKpiFilter((current) => (current === item.id ? null : item.id))}
              >
                <small>{item.label}</small>
                <strong>{item.value == null ? "—" : item.value}</strong>
              </button>
            );
          })}
          <button
            type="button"
            className={`wb-kpi-ocr-toggle${ocrDetailOpen ? " is-open" : ""}`}
            aria-expanded={ocrDetailOpen}
            onClick={() => setOcrDetailOpen((open) => !open)}
          >
            OCR 상세 보기 {ocrDetailOpen ? "▴" : "▾"}
          </button>
        </div>
        {ocrDetailOpen ? (
          <div className="wb-kpi-ocr-detail" aria-label="OCR 상세 지표">
            {ocrKpi.map((item) => (
              <span key={item.label}>
                {item.label} <strong>{item.value == null ? "—" : item.value}</strong>
              </span>
            ))}
          </div>
        ) : null}
      </div>

      <section className="wb-desk-embed" aria-label="발주 작업대">
        <OrderDeskWorkbench
          apiBase={apiBase}
          orderId={activeOrder?.order_id || null}
          orderFilename={activeOrder?.filename || null}
          documents={documents}
          matchRunId={pipeline?.match_run_id || null}
          pipelineId={pipeline?.pipeline_id || null}
          exportId={exportId}
          embedded
          kpiFilter={kpiFilter}
          onKpiFilterClear={() => setKpiFilter(null)}
          onDeskStats={setDeskLive}
          onExportReady={(id) =>
            onPipelineChange(
              pipeline
                ? { ...pipeline, export_id: id, export: { export_id: id } }
                : pipeline,
            )
          }
        />
      </section>
    </section>
  );
}
