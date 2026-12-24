"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
import {
  API_BASE,
  fetchAgentStatus,
  getApiBase,
  getStoredAgentToken,
  installAgentFetchAuthPatch,
  isOperationsHost,
  resolveApiBase,
  responseMessage,
  restoreAgentSession,
  setStoredAgentToken,
} from "../lib/api";
import {
  resolveAgentPhase,
  type AgentConnectionState,
} from "../lib/agentConnection";
import { fetchReleaseManifest } from "../lib/releases";

/** After page open, treat health failures as "starting" for this long (autostart lag). */
const AGENT_STARTING_WINDOW_MS = 90_000;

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
  document_ids?: string[];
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
  const [connection, setConnection] = useState<AgentConnectionState>({
    mode: "local",
    healthOk: null,
    agent: null,
    paired: false,
    helpKind: null,
    phase: "checking",
    latestVersion: null,
  });
  const connectionMetaRef = useRef({ startedAt: 0, sawHealthy: false });
  useEffect(() => {
    connectionMetaRef.current.startedAt = Date.now();
  }, []);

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

  const refreshConnection = useCallback(async () => {
    const operations = isOperationsHost();
    installAgentFetchAuthPatch();

    const portProbe = await resolveApiBase({ timeoutMs: 2500, force: true });
    const resolved = portProbe.base || "";
    setApiBase(resolved);

    const manifest = operations ? await fetchReleaseManifest(4000) : null;
    const latestVersion = manifest?.latestVersion || null;

    const ok = Boolean(resolved);
    setHealthOk(ok);
    if (ok) connectionMetaRef.current.sawHealthy = true;
    const startedAt = connectionMetaRef.current.startedAt || Date.now();
    if (!connectionMetaRef.current.startedAt) {
      connectionMetaRef.current.startedAt = startedAt;
    }
    const agentStarting =
      !ok &&
      !connectionMetaRef.current.sawHealthy &&
      Date.now() - startedAt < AGENT_STARTING_WINDOW_MS;

    const agent = ok ? await fetchAgentStatus(2500) : null;
    let paired = !operations ? true : false;
    let helpKind: string | null = null;

    if (operations && ok) {
      if (!agent?.paired) {
        setStoredAgentToken(null);
        paired = false;
        helpKind = "pairing_required";
      } else {
        let token = getStoredAgentToken();
        if (!token) {
          const restored = await restoreAgentSession();
          if (restored.ok && restored.token) token = restored.token;
        }
        if (token) {
          try {
            const probe = await fetch(`${resolved}/api/pdfs`, {
              signal: AbortSignal.timeout(4000),
              headers: { Authorization: `Bearer ${token}` },
            });
            if (probe.status === 401) {
              setStoredAgentToken(null);
              const restored = await restoreAgentSession();
              if (restored.ok && restored.token) {
                const retry = await fetch(`${resolved}/api/pdfs`, {
                  signal: AbortSignal.timeout(4000),
                  headers: { Authorization: `Bearer ${restored.token}` },
                });
                paired = retry.ok;
                if (!paired) {
                  setStoredAgentToken(null);
                  helpKind = "token_revoked";
                }
              } else {
                paired = false;
                helpKind = restored.error === "token_revoked" ? "token_revoked" : "pairing_required";
              }
            } else if (probe.ok) {
              paired = true;
            } else {
              paired = Boolean(agent?.paired);
            }
          } catch {
            paired = Boolean(token) && Boolean(agent?.paired);
          }
        } else {
          paired = false;
          helpKind = "token_revoked";
        }
      }
    }

    if (operations && !ok) helpKind = agentStarting ? "agent_starting" : "agent_down";
    else if (operations && ok && !paired && !helpKind) helpKind = "pairing_required";

    const mode = operations ? "operations" : "local";
    const effectivePaired = operations ? paired : ok;
    const phase = resolveAgentPhase({
      mode,
      healthOk: resolved ? ok : false,
      paired: effectivePaired,
      agent,
      latestVersion,
      agentStarting,
    });

    setConnection({
      mode,
      healthOk: resolved ? ok : false,
      agent,
      paired: effectivePaired,
      helpKind,
      phase,
      latestVersion,
      activePort: portProbe.activePort,
      preferredPortOk: portProbe.preferredOk,
      legacyPortOk: portProbe.legacyOk,
    });
    return { ok, paired: effectivePaired, resolved, operations, portProbe };
  }, []);
  useEffect(() => {
    let alive = true;

    async function boot() {
      const snap = await refreshConnection();
      if (!alive) return;
      if (!snap.resolved) {
        setSessionBootNotice(
          "API 주소를 확인할 수 없습니다. Local OCR Agent 설치·실행 후 다시 열어주세요.",
        );
        return;
      }
      if (!snap.ok) {
        const bothDown =
          snap.portProbe?.preferredOk === false && snap.portProbe?.legacyOk === false;
        setSessionBootNotice(
          snap.operations
            ? bothDown
              ? "Local Agent 연결 실패 — :18000(신규)·:8000(구버전) 모두 응답 없음. 설치·실행 후 새로고침하세요."
              : "Local Agent 기동 대기 중 — Windows 로그인 후 자동 실행됩니다. 잠시만 기다려 주세요."
            : bothDown
              ? "백엔드 연결 안 됨 — :18000(신규)·:8000(구버전) 모두 응답 없음. Agent를 켠 뒤 새로고침하세요."
              : "백엔드 연결 안 됨 — PC에서 API(:18000 우선, :8000 호환)를 켠 뒤 새로고침하세요.",
        );
        return;
      }
      if (snap.operations && !snap.paired) {
        setSessionBootNotice("최초 페어링 필요 — PC에서 연결 코드를 생성한 뒤 상단에 한 번만 입력하세요.");
        return;
      }

      try {
        // Preserve work data across refresh. Explicit reset stays on the
        // "테스트 데이터 초기화" button only — never auto-purge on boot.
        const controller = new AbortController();
        const timer = window.setTimeout(() => controller.abort(), 8000);
        let docsResponse: Response;
        try {
          docsResponse = await fetch(`${snap.resolved}/api/pdfs`, { signal: controller.signal });
        } finally {
          window.clearTimeout(timer);
        }
        if (!docsResponse.ok) throw new Error(await responseMessage(docsResponse));
        const docs = (await docsResponse.json()) as PdfDocument[];
        setDocuments(docs);
        await refreshOcr();
        await refreshSessionInfo();

        const ordersResponse = await fetch(`${snap.resolved}/api/orders`, {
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

        const latestResponse = await fetch(`${snap.resolved}/api/receiving/pipelines/latest`, {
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
        if (alive) {
          setHealthOk(false);
          setSessionBootNotice(
            "백엔드 연결 안 됨 — 화면은 열립니다. PC에서 API(:18000 우선, :8000 호환)를 켠 뒤 새로고침하세요.",
          );
        }
      }
    }
    void boot();
    // Adaptive polling: faster while disconnected, slower when healthy+paired.
    let delayMs = 4000;
    let timer: number | undefined;
    const schedule = () => {
      timer = window.setTimeout(() => {
        void refreshConnection().then((snap) => {
          if (!alive) return;
          delayMs = snap.ok && snap.paired ? 15000 : snap.ok ? 6000 : 4000;
          schedule();
        });
      }, delayMs);
    };
    schedule();
    return () => {
      alive = false;
      if (timer) window.clearTimeout(timer);
    };
  }, [refreshConnection, refreshOcr, refreshSessionInfo]);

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
      duplicates?: { filename: string; message: string; existing_id?: string }[];
    };
    await refreshDocuments();
    return {
      files: payload.files || payload.uploaded || [],
      errors: payload.errors || [],
      duplicates: payload.duplicates || [],
    };
  }

  async function runOcr(documentIds?: string[]) {
    if (!apiBase) throw new Error("API 서버가 연결되지 않았습니다.");
    setOcrBusy(true);
    try {
      const body: { dpi: number; source: string; document_ids?: string[] } = {
        dpi: 200,
        source: "rendered",
      };
      if (documentIds?.length) body.document_ids = documentIds;
      const response = await fetch(`${apiBase}/api/ocr/batch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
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
        pipelineDocumentIds={pipeline?.document_ids || null}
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
        onClearWorkSession={async () => {
          setDocuments([]);
          setOcrStatus(null);
          setPipeline(null);
          setActiveOrder(null);
          setReviewQueue([]);
          setSessionBootNotice("이전 장끼·발주 작업을 지우고 새 작업으로 시작합니다");
          // Refresh in parallel — do not serialize round-trips before upload continues.
          await Promise.all([refreshDocuments(), refreshOcr(), refreshSessionInfo()]);
        }}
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
    <AppShell
      section={section}
      onNavigate={navigate}
      healthOk={healthOk}
      connection={connection}
      onPaired={() => {
        void refreshConnection().then((snap) => {
          if (snap.ok && snap.paired) {
            setSessionBootNotice("Local Agent 페어링 완료 · 작업을 시작할 수 있습니다.");
            void refreshDocuments().catch(() => undefined);
            void refreshOcr();
            void refreshSessionInfo();
          }
        });
      }}
    >
      {content}
    </AppShell>
  );
}
