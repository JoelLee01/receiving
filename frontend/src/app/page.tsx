"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import AppShell, { type AppSection } from "../components/AppShell";
import ExceptionReviewView, { type ReviewQueueItem } from "../components/ExceptionReviewView";
import OrderDeskWorkbench from "../components/OrderDeskWorkbench";
import ReceivingWorkbench from "../components/ReceivingWorkbench";
import {
  HistoryView,
  MisongExchangeView,
  OrdersView,
  SettingsView,
  SuppliersView,
  VaultView,
} from "../components/SecondaryViews";
import { API_BASE, checkHealth, getApiBase, responseMessage } from "../lib/api";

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

type PipelineResult = {
  pipeline_id: string;
  match_run_id: string;
  receiving_run_id: string;
  order_id?: string;
  order_filename?: string | null;
  export_id?: string | null;
  summary: Record<string, unknown>;
  export?: { export_id: string } | null;
  csv_skipped?: Array<Record<string, unknown>>;
  exceptions?: Array<Record<string, unknown>>;
  receiving?: Record<string, unknown>;
};

export default function HomePage() {
  const [section, setSection] = useState<AppSection>("workbench");
  const [documents, setDocuments] = useState<PdfDocument[]>([]);
  const [ocrStatus, setOcrStatus] = useState<OcrStatusResponse | null>(null);
  const [ocrBusy, setOcrBusy] = useState(false);
  const [healthOk, setHealthOk] = useState<boolean | null>(null);
  const [pipeline, setPipeline] = useState<PipelineResult | null>(null);
  const [activeOrder, setActiveOrder] = useState<{
    order_id: string;
    filename: string;
    row_count: number;
  } | null>(null);
  const [reviewQueue, setReviewQueue] = useState<ReviewQueueItem[]>([]);
  const [reviewIndex, setReviewIndex] = useState(0);
  const [sessionInfo, setSessionInfo] = useState<{
    mode: string;
    active: boolean;
    learning?: { option_rules?: number; supplier_alias_entries?: number; product_field_entries?: number };
    temp_counts?: Record<string, number>;
  } | null>(null);
  const [sessionBootNotice, setSessionBootNotice] = useState("");
  const [apiBase, setApiBase] = useState(API_BASE);

  const refreshDocuments = useCallback(async () => {
    const base = getApiBase();
    if (!base) throw new Error("API 서버가 연결되지 않았습니다.");
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch(`${base}/api/pdfs`, { signal: controller.signal });
      if (!response.ok) throw new Error(await responseMessage(response));
      const docs = (await response.json()) as PdfDocument[];
      setDocuments(docs);
      return docs;
    } finally {
      window.clearTimeout(timer);
    }
  }, []);

  const refreshOcr = useCallback(async () => {
    const base = getApiBase();
    if (!base) {
      setOcrStatus({
        summary: { total: 0, success: 0, failed: 0, pending: 0, running: 0 },
        documents: [],
      });
      return;
    }
    try {
      const controller = new AbortController();
      const timer = window.setTimeout(() => controller.abort(), 8000);
      let response: Response;
      try {
        response = await fetch(`${base}/api/ocr/status?dpi=200&source=rendered`, {
          signal: controller.signal,
        });
      } finally {
        window.clearTimeout(timer);
      }
      if (!response.ok) {
        // Session reset / mid-delete can briefly fail; keep workbench usable.
        setOcrStatus({
          summary: { total: 0, success: 0, failed: 0, pending: 0, running: 0 },
          documents: [],
        });
        return;
      }
      setOcrStatus((await response.json()) as OcrStatusResponse);
    } catch {
      setOcrStatus({
        summary: { total: 0, success: 0, failed: 0, pending: 0, running: 0 },
        documents: [],
      });
    }
  }, []);

  const refreshSessionInfo = useCallback(async () => {
    const base = getApiBase();
    if (!base) return;
    try {
      const controller = new AbortController();
      const timer = window.setTimeout(() => controller.abort(), 5000);
      let response: Response;
      try {
        response = await fetch(`${base}/api/system/session`, { signal: controller.signal });
      } finally {
        window.clearTimeout(timer);
      }
      if (!response.ok) return;
      const payload = (await response.json()) as {
        mode: string;
        active: boolean;
        learning?: { option_rules?: number; supplier_alias_entries?: number; product_field_entries?: number };
        temp_counts?: Record<string, number>;
      };
      setSessionInfo(payload);
    } catch {
      // Offline — keep shell usable.
    }
  }, []);

  useEffect(() => {
    let alive = true;
    const resolved = getApiBase();
    setApiBase(resolved);

    async function boot() {
      if (!resolved) {
        if (alive) {
          setHealthOk(false);
          setSessionBootNotice(
            "클라우드 UI · API 미연결 — 화면만 열립니다. 입고/OCR은 PC에서 백엔드(:8000)와 함께 로컬로 쓰세요.",
          );
        }
        return;
      }

      const ok = await checkHealth(2500);
      if (alive) setHealthOk(ok);
      if (!ok) {
        if (alive) {
          setSessionBootNotice(
            "백엔드 연결 안 됨 — 화면은 열립니다. PC에서 API(:8000)를 켠 뒤 새로고침하세요.",
          );
        }
        return;
      }

      try {
        // Preserve work data across refresh. Explicit reset stays on the
        // "테스트 데이터 초기화" button only — never auto-purge on boot.
        const controller = new AbortController();
        const timer = window.setTimeout(() => controller.abort(), 8000);
        let docsResponse: Response;
        try {
          docsResponse = await fetch(`${resolved}/api/pdfs`, { signal: controller.signal });
        } finally {
          window.clearTimeout(timer);
        }
        if (!docsResponse.ok) throw new Error(await responseMessage(docsResponse));
        const docs = (await docsResponse.json()) as PdfDocument[];
        // Always apply list/pipeline restore even under React Strict Mode remounts.
        setDocuments(docs);
        await refreshOcr();
        await refreshSessionInfo();

        const ordersResponse = await fetch(`${resolved}/api/orders`, {
          signal: AbortSignal.timeout(8000),
        });
        if (ordersResponse.ok) {
          const orders = (await ordersResponse.json()) as Array<{
            order_id: string;
            filename: string;
            row_count: number;
          }>;
          if (orders.length) {
            const preferred =
              orders.find((item) => /완료|발주/.test(item.filename)) || orders[0];
            setActiveOrder({
              order_id: preferred.order_id,
              filename: preferred.filename,
              row_count: preferred.row_count,
            });
          }
        }

        const latestResponse = await fetch(`${resolved}/api/receiving/pipelines/latest`, {
          signal: AbortSignal.timeout(8000),
        });
        if (latestResponse.ok) {
          const latest = (await latestResponse.json()) as {
            pipeline?: PipelineResult | null;
          };
          if (latest.pipeline) {
            setPipeline(latest.pipeline);
            if (latest.pipeline.order_id) {
              setActiveOrder((current) =>
                current ?? {
                  order_id: String(latest.pipeline?.order_id),
                  filename: String(latest.pipeline?.order_filename || "발주.xlsx"),
                  row_count: Number(latest.pipeline?.summary?.order_rows || 0),
                },
              );
            }
            setSessionBootNotice(
              `작업 복원 · 파이프라인 ${String(latest.pipeline.pipeline_id).slice(0, 8)}… · 상품 후보 ${
                Number(
                  latest.pipeline.summary?.product_candidate_rows ??
                    latest.pipeline.summary?.janggi_product_rows ??
                    latest.pipeline.summary?.ocr_product_rows ??
                    0,
                )
              } · 유효 ${Number(latest.pipeline.summary?.janggi_usable_rows ?? latest.pipeline.summary?.usable_ocr ?? 0)}`,
            );
          } else if (docs.length) {
            setSessionBootNotice(
              `저장된 장끼 ${docs.length}건 복원 · 발주 업로드 또는 파이프라인 재생성으로 연결하세요`,
            );
          }
        }
      } catch {
        // Keep shell usable even if backend is briefly down.
        if (alive) {
          setHealthOk(false);
          setSessionBootNotice(
            "백엔드 연결 안 됨 — 화면은 열립니다. PC에서 API(:8000)를 켠 뒤 새로고침하세요.",
          );
        }
      }
    }
    void boot();
    const timer = window.setInterval(() => {
      void checkHealth(2500).then((ok) => {
        if (alive) setHealthOk(ok);
      });
    }, 10000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [refreshOcr, refreshSessionInfo]);

  useEffect(() => {
    if (documents.length || pipeline || activeOrder) {
      void refreshSessionInfo();
    }
  }, [documents.length, pipeline, activeOrder, refreshSessionInfo]);

  async function uploadPdfs(files: File[]) {
    if (!apiBase) throw new Error("API 서버가 연결되지 않았습니다.");
    const formData = new FormData();
    for (const file of files) formData.append("files", file);
    const response = await fetch(`${apiBase}/api/pdfs`, { method: "POST", body: formData });
    if (!response.ok) throw new Error(await responseMessage(response));
    const payload = (await response.json()) as {
      files?: PdfDocument[];
      uploaded?: PdfDocument[];
      errors?: { filename: string; message: string }[];
      duplicates?: { filename: string; message: string }[];
    };
    await refreshDocuments();
    return {
      files: payload.files || payload.uploaded || [],
      errors: payload.errors || [],
      duplicates: payload.duplicates || [],
    };
  }

  async function runOcr() {
    if (!apiBase) throw new Error("API 서버가 연결되지 않았습니다.");
    setOcrBusy(true);
    try {
      const response = await fetch(`${apiBase}/api/ocr/batch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ dpi: 200, source: "rendered" }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const result = (await response.json()) as {
        summary: { success: number; failed: number; skipped: number };
      };
      await refreshOcr();
      return result;
    } finally {
      setOcrBusy(false);
    }
  }

  async function retryOcr(documentId: string) {
    if (!apiBase) throw new Error("API 서버가 연결되지 않았습니다.");
    setOcrBusy(true);
    try {
      const response = await fetch(
        `${apiBase}/api/ocr/documents/${documentId}/retry?dpi=200&source=rendered`,
        { method: "POST" },
      );
      if (!response.ok) throw new Error(await responseMessage(response));
      await refreshOcr();
    } finally {
      setOcrBusy(false);
    }
  }

  async function deletePdf(documentId: string) {
    if (!apiBase) throw new Error("API 서버가 연결되지 않았습니다.");
    const response = await fetch(`${apiBase}/api/pdfs/${documentId}`, { method: "DELETE" });
    if (!response.ok && response.status !== 204) throw new Error(await responseMessage(response));
    const docs = await refreshDocuments();
    await refreshOcr();
    if (!docs.length) {
      setPipeline(null);
      setActiveOrder(null);
    }
  }

  async function purgeAllPdfs() {
    if (!apiBase) throw new Error("API 서버가 연결되지 않았습니다.");
    const response = await fetch(`${apiBase}/api/pdfs/purge-all`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm: true }),
    });
    if (!response.ok) throw new Error(await responseMessage(response));
    const result = (await response.json()) as {
      ok: boolean;
      purged_document_count: number;
      purged_zip_count: number;
      remaining_document_count: number;
      failures: Array<{ path: string; error: string }>;
    };
    setPipeline(null);
    setActiveOrder(null);
    await refreshDocuments();
    await refreshOcr();
    return result;
  }

  const ocrById = useMemo(() => {
    const map: Record<string, { status: string; item_count?: number | null }> = {};
    for (const item of ocrStatus?.documents || []) {
      map[item.document_id] = { status: item.status, item_count: item.item_count };
    }
    return map;
  }, [ocrStatus]);

  function navigate(next: AppSection) {
    if (next !== "review") {
      setReviewQueue([]);
      setReviewIndex(0);
    }
    setSection(next);
  }

  let content: React.ReactNode = null;
  if (section === "review" && reviewQueue.length) {
    content = (
      <ExceptionReviewView
        apiBase={apiBase}
        queue={reviewQueue}
        initialIndex={reviewIndex}
        orderId={activeOrder?.order_id || null}
        pipelineId={pipeline?.pipeline_id || null}
        matchRunId={pipeline?.match_run_id || null}
        onBack={() => {
          void (async () => {
            try {
              const response = await fetch(
                `${apiBase}/api/receiving/pipelines/latest/refresh`,
                { method: "POST" },
              );
              if (response.ok) {
                const payload = (await response.json()) as { pipeline?: PipelineResult | null };
                if (payload.pipeline) setPipeline(payload.pipeline);
              }
            } catch {
              // Fall through to workbench with last known pipeline.
            }
            navigate("workbench");
          })();
        }}
        onQueueFinished={() => {
          void (async () => {
            try {
              const response = await fetch(
                `${apiBase}/api/receiving/pipelines/latest/refresh?rematch=true`,
                { method: "POST" },
              );
              if (response.ok) {
                const payload = (await response.json()) as { pipeline?: PipelineResult | null };
                if (payload.pipeline) setPipeline(payload.pipeline);
              }
            } catch {
              // Workbench still usable; latest GET also syncs.
            }
            navigate("workbench");
          })();
        }}
        onRowConfirmed={(documentId, rowId, synced) => {
          setPipeline((current) => {
            const dropDone = (list: PipelineResult["exceptions"] | undefined) =>
              (list || []).filter(
                (item) =>
                  !(
                    String(item.document_id || "") === String(documentId || "") &&
                    String(item.row_id || "") === String(rowId || "")
                  ),
              );

            if (!synced) {
              if (!current) return current;
              return {
                ...current,
                exceptions: dropDone(current.exceptions),
              };
            }
            if (!current) {
              return {
                pipeline_id: String(synced.pipeline_id || ""),
                match_run_id: String(synced.match_run_id || ""),
                receiving_run_id: String(synced.receiving_run_id || ""),
                summary: (synced.summary || {}) as Record<string, unknown>,
                exceptions: dropDone(
                  synced.exceptions as PipelineResult["exceptions"],
                ),
                csv_skipped: synced.csv_skipped as PipelineResult["csv_skipped"],
              };
            }
            const fromServer = (synced.exceptions ||
              current.exceptions) as PipelineResult["exceptions"];
            return {
              ...current,
              summary: {
                ...current.summary,
                ...(synced.summary || {}),
              },
              exceptions: dropDone(fromServer),
              csv_skipped: (synced.csv_skipped ||
                current.csv_skipped) as PipelineResult["csv_skipped"],
              match_run_id: String(synced.match_run_id || current.match_run_id),
              receiving_run_id: String(
                synced.receiving_run_id || current.receiving_run_id,
              ),
            };
          });
        }}
      />
    );
  } else if (section === "orderDesk") {
    content = (
      <OrderDeskWorkbench
        apiBase={apiBase}
        orderId={activeOrder?.order_id || pipeline?.order_id || null}
        orderFilename={activeOrder?.filename || pipeline?.order_filename || null}
        documents={documents}
        matchRunId={pipeline?.match_run_id || null}
        pipelineId={pipeline?.pipeline_id || null}
        exportId={pipeline?.export_id || null}
        onExportReady={(id) =>
          setPipeline((prev) => (prev ? { ...prev, export_id: id } : prev))
        }
      />
    );
  } else if (section === "vault") {
    content = (
      <VaultView
        apiBase={apiBase}
        documents={documents}
        ocrBusy={ocrBusy}
        ocrById={ocrById}
        onDelete={deletePdf}
        onRetry={retryOcr}
        onPurgeAll={purgeAllPdfs}
      />
    );
  } else if (section === "suppliers") {
    content = <SuppliersView apiBase={apiBase} />;
  } else if (section === "orders") {
    content = <OrdersView apiBase={apiBase} />;
  } else if (section === "misong") {
    content = <MisongExchangeView pipeline={pipeline as never} />;
  } else if (section === "history") {
    content = <HistoryView apiBase={apiBase} />;
  } else if (section === "settings") {
    content = (
      <SettingsView
        apiBase={apiBase}
        onTestResetComplete={async () => {
          setPipeline(null);
          setActiveOrder(null);
          setReviewQueue([]);
          setSessionBootNotice("테스트 데이터 초기화 완료 · 빈 작업대");
          await refreshDocuments();
          await refreshOcr();
          await refreshSessionInfo();
        }}
      />
    );
  } else {
    content = (
      <ReceivingWorkbench
        apiBase={apiBase}
        documents={documents}
        ocrStatus={ocrStatus}
        ocrBusy={ocrBusy}
        onRefreshOcr={refreshOcr}
        onUploadPdfs={uploadPdfs}
        onRunOcr={runOcr}
        onRetryOcr={retryOcr}
        pipeline={pipeline as never}
        onPipelineChange={setPipeline as never}
        activeOrder={activeOrder}
        onActiveOrderChange={setActiveOrder}
        sessionInfo={sessionInfo}
        sessionBootNotice={sessionBootNotice}
        onOpenReview={(target, queue) => {
          const items = (queue && queue.length ? queue : [target]).filter(
            (item) => item.documentId,
          );
          if (!items.length) return;
          const start = Math.max(
            0,
            items.findIndex(
              (item) =>
                item.documentId === target.documentId &&
                (item.rowId || "") === (target.rowId || ""),
            ),
          );
          setReviewQueue(items);
          setReviewIndex(start === -1 ? 0 : start);
          setSection("review");
        }}
        onOpenTestReset={() => {
          try {
            window.sessionStorage.setItem("saip.openTestReset", "1");
          } catch {
            // ignore
          }
          navigate("settings");
        }}
      />
    );
  }

  return (
    <AppShell section={section} onNavigate={navigate} healthOk={healthOk}>
      {content}
    </AppShell>
  );
}
