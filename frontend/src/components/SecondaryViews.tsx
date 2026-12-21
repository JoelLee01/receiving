"use client";

import { useEffect, useState } from "react";
import { responseMessage, todayLabel } from "../lib/api";
import type { ExceptionItem } from "./ReceivingWorkbench";

function useTodayLabel(): string {
  const [today, setToday] = useState("");
  useEffect(() => {
    setToday(todayLabel(new Date()));
  }, []);
  return today || "—";
}

type PdfDocument = {
  id: string;
  filename: string;
  page_count: number;
  size_bytes: number;
};

type OrderInfo = {
  order_id: string;
  filename: string;
  row_count: number;
  created_at?: string;
};

type AliasEntry = {
  entry_id: string;
  order_supplier: string;
  aliases?: string[];
  status: string;
};

type PipelineLike = {
  export_id?: string | null;
  export?: { export_id: string } | null;
  summary?: {
    missing_qty_total?: number;
    exchange_count?: number;
    order_rows_not_in_janggi?: number;
  };
  csv_skipped?: Array<{
    supplier?: string;
    product_name?: string;
    option?: string;
    process_status?: string;
    reasons?: string[];
  }>;
  receiving?: {
    exchange_deductions?: Array<{
      supplier?: string;
      product_name?: string;
      option?: string;
      quantity?: number;
    }>;
    misong_review_suppliers?: Array<{
      supplier?: string;
      item?: string;
      reason?: string;
      action?: string;
    }>;
  };
  exceptions?: ExceptionItem[];
} | null;

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

type PurgePreview = {
  document_count: number;
  zip_count: number;
  documents: Array<{ document_id: string; filename: string }>;
  zips: string[];
  will_delete: string[];
  will_preserve: string[];
};

type PurgeResult = {
  ok: boolean;
  purged_document_count: number;
  purged_zip_count: number;
  remaining_document_count: number;
  failures: Array<{ path: string; error: string }>;
};

export function VaultView({
  apiBase,
  documents,
  ocrBusy,
  onDelete,
  onRetry,
  onPurgeAll,
  ocrById,
}: {
  apiBase: string;
  documents: PdfDocument[];
  ocrBusy: boolean;
  onDelete: (id: string) => Promise<void>;
  onRetry: (id: string) => Promise<void>;
  onPurgeAll: () => Promise<PurgeResult | void>;
  ocrById: Record<string, { status: string; item_count?: number | null }>;
}) {
  const today = useTodayLabel();
  const [purgeBusy, setPurgeBusy] = useState(false);
  const [purgeError, setPurgeError] = useState("");
  const [purgeNotice, setPurgeNotice] = useState("");
  const [preview, setPreview] = useState<PurgePreview | null>(null);

  async function openPurgePreview() {
    setPurgeError("");
    setPurgeNotice("");
    try {
      const response = await fetch(`${apiBase}/api/pdfs/purge-preview`);
      if (!response.ok) throw new Error(await responseMessage(response));
      setPreview((await response.json()) as PurgePreview);
    } catch (error) {
      setPurgeError(error instanceof Error ? error.message : "삭제 대상 조회 실패");
    }
  }

  async function confirmPurgeAll() {
    if (!preview) return;
    const confirmed = window.confirm(
      `장끼 전체 삭제 (위험)\n\n` +
        `삭제: PDF ${preview.document_count}건 · ZIP ${preview.zip_count}건\n` +
        `함께 삭제: OCR·검수 sidecar·처리 상태·해시 인덱스\n` +
        `보존: 발주 엑셀 · 거래처 alias · 상품 학습 · 처리 이력 · export\n\n` +
        `이 작업은 되돌릴 수 없습니다. 계속할까요?`,
    );
    if (!confirmed) return;
    setPurgeBusy(true);
    setPurgeError("");
    try {
      const result = (await onPurgeAll()) || {
        ok: true,
        purged_document_count: 0,
        purged_zip_count: 0,
        remaining_document_count: 0,
        failures: [],
      };
      setPreview(null);
      const failCount = result.failures?.length || 0;
      setPurgeNotice(
        failCount
          ? `부분 삭제: PDF ${result.purged_document_count} · ZIP ${result.purged_zip_count} · 실패 ${failCount}`
          : `전체 삭제 완료: PDF ${result.purged_document_count} · ZIP ${result.purged_zip_count}`,
      );
    } catch (error) {
      setPurgeError(error instanceof Error ? error.message : "장끼 전체 삭제 실패");
    } finally {
      setPurgeBusy(false);
    }
  }

  return (
    <section className="wb">
      <header className="wb-header">
        <div className="wb-crumb">
          <span>장끼 보관함</span>
        </div>
        <time className="wb-date">{today}</time>
        <div className="wb-header-row">
          <div>
            <h1>장끼 보관함</h1>
            <p>로컬에 저장된 장끼 PDF 목록입니다. OCR 재시도와 삭제를 할 수 있습니다.</p>
          </div>
          <button
            type="button"
            className="wb-danger-btn"
            disabled={purgeBusy || documents.length === 0}
            onClick={() => void openPurgePreview()}
          >
            장끼 전체 삭제
          </button>
        </div>
      </header>

      <div className="wb-danger-banner" role="note">
        <strong>위험 작업</strong>
        <span>
          전체 삭제는 장끼 PDF·OCR·검수 기록만 제거합니다. 발주·거래처 alias·상품 학습·처리 이력·완료
          파일은 유지됩니다.
        </span>
      </div>

      {purgeError ? (
        <p className="wb-alert is-error" role="alert">
          {purgeError}
        </p>
      ) : null}
      {purgeNotice ? <p className="wb-alert is-info">{purgeNotice}</p> : null}

      {preview ? (
        <div className="wb-card wb-purge-card">
          <header className="wb-card-head">
            <h2>삭제 대상 확인</h2>
            <small>
              PDF {preview.document_count} · ZIP {preview.zip_count}
            </small>
          </header>
          <div className="wb-purge-cols">
            <div>
              <h3>삭제</h3>
              <ul>
                {preview.will_delete.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
              {preview.documents.length ? (
                <p className="wb-hint">
                  파일 예:{" "}
                  {preview.documents
                    .slice(0, 8)
                    .map((item) => item.filename)
                    .join(", ")}
                  {preview.documents.length > 8 ? " …" : ""}
                </p>
              ) : null}
            </div>
            <div>
              <h3>보존</h3>
              <ul>
                {preview.will_preserve.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>
          </div>
          <div className="wb-row-actions">
            <button type="button" className="wb-link-btn" disabled={purgeBusy} onClick={() => setPreview(null)}>
              취소
            </button>
            <button
              type="button"
              className="wb-danger-btn"
              disabled={purgeBusy || preview.document_count + preview.zip_count === 0}
              onClick={() => void confirmPurgeAll()}
            >
              {purgeBusy ? "삭제 중…" : "최종 확인 후 삭제"}
            </button>
          </div>
        </div>
      ) : null}

      <div className="wb-card">
        {documents.length === 0 ? (
          <div className="wb-empty">저장된 장끼가 없습니다. 입고 작업대에서 업로드하세요.</div>
        ) : (
          <div className="wb-table-wrap">
            <table className="wb-table">
              <thead>
                <tr>
                  <th>파일명</th>
                  <th>페이지</th>
                  <th>크기</th>
                  <th>OCR</th>
                  <th>OCR 박스</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {documents.map((doc) => {
                  const ocr = ocrById[doc.id];
                  return (
                    <tr key={doc.id}>
                      <td>{doc.filename}</td>
                      <td>{doc.page_count}</td>
                      <td>{formatSize(doc.size_bytes)}</td>
                      <td>{ocr?.status || "대기"}</td>
                      <td>{ocr?.item_count ?? "—"}</td>
                      <td className="wb-row-actions">
                        {ocr?.status === "failed" ? (
                          <button
                            type="button"
                            className="wb-link-btn"
                            disabled={ocrBusy || purgeBusy}
                            onClick={() => void onRetry(doc.id)}
                          >
                            재시도
                          </button>
                        ) : null}
                        <button
                          type="button"
                          className="wb-link-btn is-danger"
                          disabled={purgeBusy}
                          onClick={() => void onDelete(doc.id)}
                        >
                          삭제
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}

export function SuppliersView({ apiBase }: { apiBase: string }) {
  const [aliases, setAliases] = useState<AliasEntry[]>([]);
  const [orderSupplier, setOrderSupplier] = useState("");
  const [alias, setAlias] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function load() {
    const response = await fetch(`${apiBase}/api/supplier-aliases`);
    if (!response.ok) throw new Error(await responseMessage(response));
    const data = (await response.json()) as AliasEntry[] | { entries?: AliasEntry[] };
    setAliases(Array.isArray(data) ? data : data.entries || []);
  }

  useEffect(() => {
    void load().catch((loadError) =>
      setError(loadError instanceof Error ? loadError.message : "별칭 목록 로드 실패"),
    );
  }, [apiBase]);

  async function saveAlias() {
    setBusy(true);
    setError("");
    try {
      const response = await fetch(`${apiBase}/api/supplier-aliases`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ order_supplier: orderSupplier, alias, confirm: true }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      setOrderSupplier("");
      setAlias("");
      await load();
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "별칭 저장 실패");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="wb">
      <header className="wb-header">
        <div className="wb-crumb">
          <span>거래처 관리</span>
        </div>
        <h1>거래처 관리</h1>
        <p>발주 거래처명과 장끼 OCR 거래처명 별칭을 로컬에 저장합니다.</p>
      </header>
      {error ? <p className="wb-alert is-error">{error}</p> : null}
      <div className="wb-card">
        <div className="wb-form-row">
          <label>
            발주 거래처명
            <input value={orderSupplier} onChange={(event) => setOrderSupplier(event.target.value)} />
          </label>
          <label>
            장끼/OCR 별칭
            <input value={alias} onChange={(event) => setAlias(event.target.value)} />
          </label>
          <button
            type="button"
            className="wb-btn wb-btn-primary"
            disabled={busy || !orderSupplier.trim() || !alias.trim()}
            onClick={() => void saveAlias()}
          >
            별칭 저장
          </button>
        </div>
        {aliases.length === 0 ? (
          <div className="wb-empty">등록된 별칭이 없습니다.</div>
        ) : (
          <div className="wb-table-wrap">
            <table className="wb-table">
              <thead>
                <tr>
                  <th>발주 거래처</th>
                  <th>별칭</th>
                  <th>상태</th>
                </tr>
              </thead>
              <tbody>
                {aliases.map((item) => (
                  <tr key={item.entry_id}>
                    <td>{item.order_supplier}</td>
                    <td>{(item.aliases || []).join(", ") || "—"}</td>
                    <td>{item.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}

export function OrdersView({ apiBase }: { apiBase: string }) {
  const [orders, setOrders] = useState<OrderInfo[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    void (async () => {
      try {
        const response = await fetch(`${apiBase}/api/orders`);
        if (!response.ok) throw new Error(await responseMessage(response));
        setOrders((await response.json()) as OrderInfo[]);
      } catch (loadError) {
        setError(loadError instanceof Error ? loadError.message : "발주 목록 로드 실패");
      }
    })();
  }, [apiBase]);

  return (
    <section className="wb">
      <header className="wb-header">
        <div className="wb-crumb">
          <span>발주 내역</span>
        </div>
        <h1>발주 내역</h1>
        <p>업로드된 발주 엑셀 목록입니다. 원본 파일은 수정되지 않습니다.</p>
      </header>
      {error ? <p className="wb-alert is-error">{error}</p> : null}
      <div className="wb-card">
        {orders.length === 0 ? (
          <div className="wb-empty">업로드된 발주가 없습니다.</div>
        ) : (
          <div className="wb-table-wrap">
            <table className="wb-table">
              <thead>
                <tr>
                  <th>파일명</th>
                  <th>행 수</th>
                  <th>업로드 시각</th>
                  <th>ID</th>
                </tr>
              </thead>
              <tbody>
                {orders.map((order) => (
                  <tr key={order.order_id}>
                    <td>{order.filename}</td>
                    <td>{order.row_count}</td>
                    <td>{order.created_at || "—"}</td>
                    <td>
                      <code>{order.order_id.slice(0, 8)}</code>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}

export function MisongExchangeView({ pipeline }: { pipeline: PipelineLike }) {
  const misong = pipeline?.receiving?.misong_review_suppliers || [];
  const exchanges = pipeline?.receiving?.exchange_deductions || [];
  const skipped = (pipeline?.csv_skipped || []).filter(
    (item) =>
      String(item.process_status || "").includes("misong") ||
      (item.reasons || []).some((reason) => reason.includes("misong")),
  );

  return (
    <section className="wb">
      <header className="wb-header">
        <div className="wb-crumb">
          <span>미송·교환</span>
        </div>
        <h1>미송·교환</h1>
        <p>최근 입고 처리 결과의 미송 확인·교환 차감입니다. 장끼에 없는 발주 행은 자동 미송으로 보지 않습니다.</p>
      </header>
      {!pipeline ? (
        <div className="wb-card">
          <div className="wb-empty">아직 처리 결과가 없습니다. 입고 작업대에서 발주를 처리하세요.</div>
        </div>
      ) : (
        <div className="wb-split">
          <section className="wb-card">
            <header className="wb-card-head">
              <h2>미송확인 거래처</h2>
              <span className="wb-count">{misong.length}건</span>
            </header>
            <p className="wb-hint">발주수량이 있는데 장끼가 없는 거래처 · 발주자와 구두거래 확인</p>
            {misong.length === 0 ? (
              <div className="wb-empty">미송확인 거래처가 없습니다.</div>
            ) : (
              <pre className="wb-copy-block">
                {misong
                  .map((item) => item.supplier)
                  .filter(Boolean)
                  .join("\n")}
              </pre>
            )}
            {skipped.length ? (
              <p className="wb-hint">미송 기호로 CSV 제외 {skipped.length}건</p>
            ) : null}
          </section>
          <section className="wb-card">
            <header className="wb-card-head">
              <h2>교환 차감</h2>
              <span className="wb-count">{exchanges.length}건</span>
            </header>
            {exchanges.length === 0 ? (
              <div className="wb-empty">교환 차감 항목이 없습니다.</div>
            ) : (
              <div className="wb-table-wrap">
                <table className="wb-table">
                  <thead>
                    <tr>
                      <th>거래처</th>
                      <th>상품</th>
                      <th>옵션</th>
                      <th>수량</th>
                    </tr>
                  </thead>
                  <tbody>
                    {exchanges.map((item, index) => (
                      <tr key={`${item.supplier}-${index}`}>
                        <td>{item.supplier}</td>
                        <td>{item.product_name}</td>
                        <td>{item.option}</td>
                        <td>{item.quantity}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}
    </section>
  );
}

export function PlaceholderView({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <section className="wb">
      <header className="wb-header">
        <div className="wb-crumb">
          <span>{title}</span>
        </div>
        <h1>{title}</h1>
        <p>{description}</p>
      </header>
      <div className="wb-card">
        <div className="wb-empty">이 화면은 아직 구현되지 않았습니다. 가짜 데이터로 동작하는 척하지 않습니다.</div>
      </div>
    </section>
  );
}

type HistoryItem = {
  pipeline_id: string;
  created_at?: string | null;
  order_filename?: string | null;
  document_count?: number;
  suppliers?: string[];
  janggi_product_rows?: number | null;
  janggi_linked_to_order?: number | null;
  receivable_lines?: number | null;
  exception_count?: number | null;
  received_qty_total?: number | null;
  export_id?: string | null;
  download_ready?: boolean;
};

export function HistoryView({ apiBase }: { apiBase: string }) {
  const [items, setItems] = useState<HistoryItem[]>([]);
  const [notes, setNotes] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    void (async () => {
      setLoading(true);
      setError("");
      try {
        const response = await fetch(`${apiBase}/api/receiving/history?limit=40`);
        if (!response.ok) throw new Error(await responseMessage(response));
        const data = (await response.json()) as {
          items?: HistoryItem[];
          notes?: string[];
        };
        setItems(data.items || []);
        setNotes(data.notes || []);
      } catch (loadError) {
        setError(loadError instanceof Error ? loadError.message : "처리 이력 로드 실패");
      } finally {
        setLoading(false);
      }
    })();
  }, [apiBase]);

  return (
    <section className="wb">
      <header className="wb-header">
        <div className="wb-crumb">
          <span>처리 이력</span>
        </div>
        <h1>처리 이력</h1>
        <p>
          테스트 모드에서는 세션 pipeline만 보입니다. 새로고침·초기화 시 임시 이력은 지워지고, 학습 규칙만
          남습니다.
        </p>
      </header>
      {error ? <p className="wb-alert is-error">{error}</p> : null}
      {notes.length ? (
        <ul className="wb-hint" style={{ marginBottom: 12 }}>
          {notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      ) : null}
      <div className="wb-card">
        {loading ? (
          <div className="wb-empty">이력을 불러오는 중…</div>
        ) : items.length === 0 ? (
          <div className="wb-empty">저장된 처리 이력이 없습니다. 입고 작업대에서 발주 처리를 실행하세요.</div>
        ) : (
          <div className="wb-table-wrap">
            <table className="wb-table">
              <thead>
                <tr>
                  <th>처리 시각</th>
                  <th>발주 파일</th>
                  <th>장끼 수</th>
                  <th>거래처 샘플</th>
                  <th>상품 행</th>
                  <th>연결/입고</th>
                  <th>예외</th>
                  <th>결과</th>
                  <th>다운로드</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.pipeline_id}>
                    <td>{item.created_at || "—"}</td>
                    <td>{item.order_filename || "—"}</td>
                    <td>{item.document_count ?? "—"}</td>
                    <td>{(item.suppliers || []).slice(0, 3).join(", ") || "—"}</td>
                    <td>{item.janggi_product_rows ?? "—"}</td>
                    <td>
                      {item.janggi_linked_to_order ?? "—"} / {item.receivable_lines ?? "—"}
                    </td>
                    <td>{item.exception_count ?? "—"}</td>
                    <td>
                      입고 {item.received_qty_total ?? 0}개
                      {item.download_ready ? (
                        <span className="wb-badge is-ok" style={{ marginLeft: 6 }}>
                          파일 있음
                        </span>
                      ) : (
                        <span className="wb-badge is-muted" style={{ marginLeft: 6 }}>
                          export 없음
                        </span>
                      )}
                    </td>
                    <td>
                      {item.download_ready && item.export_id ? (
                        <a href={`${apiBase}/api/receiving/exports/${item.export_id}/receiving_csv`}>
                          CSV
                        </a>
                      ) : (
                        "—"
                      )}
                      {item.download_ready && item.export_id ? (
                        <>
                          {" · "}
                          <a href={`${apiBase}/api/receiving/exports/${item.export_id}/complete_xlsx`}>
                            XLSX
                          </a>
                        </>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}

type TestResetPreview = {
  document_count: number;
  zip_count: number;
  will_delete: string[];
  will_preserve: string[];
  extra_counts?: Record<string, number>;
  documents?: Array<{ filename: string }>;
};

type TestResetResult = {
  ok?: boolean;
  purged_document_count?: number;
  purged_zip_count?: number;
  removed?: Record<string, number>;
  failures?: Array<{ path: string; error: string }>;
  preserved_paths?: Record<string, boolean>;
};

export function SettingsView({
  apiBase,
  onTestResetComplete,
}: {
  apiBase?: string;
  onTestResetComplete?: () => Promise<void> | void;
} = {}) {
  const [brandLabel, setBrandLabel] = useState("이 PC");
  const [savedNotice, setSavedNotice] = useState("");
  const [resetBusy, setResetBusy] = useState(false);
  const [resetError, setResetError] = useState("");
  const [resetNotice, setResetNotice] = useState("");
  const [resetPreview, setResetPreview] = useState<TestResetPreview | null>(null);

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem("saip.localBrandLabel");
      if (saved?.trim()) setBrandLabel(saved.trim());
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    try {
      if (window.sessionStorage.getItem("saip.openTestReset") === "1") {
        window.sessionStorage.removeItem("saip.openTestReset");
        void openResetPreview();
      }
    } catch {
      // ignore
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiBase]);

  function saveBrandLabel() {
    try {
      window.localStorage.setItem("saip.localBrandLabel", brandLabel.trim() || "이 PC");
      setSavedNotice("이 PC 표시 이름만 저장했습니다. 데이터 폴더는 아직 분리되지 않습니다.");
    } catch {
      setSavedNotice("로컬 저장에 실패했습니다.");
    }
  }

  async function openResetPreview() {
    if (!apiBase) {
      setResetError("API 주소가 없습니다.");
      return;
    }
    setResetError("");
    setResetNotice("");
    try {
      const response = await fetch(`${apiBase}/api/system/test-reset/preview`);
      if (!response.ok) throw new Error(await responseMessage(response));
      setResetPreview((await response.json()) as TestResetPreview);
    } catch (error) {
      setResetError(error instanceof Error ? error.message : "초기화 대상 조회 실패");
    }
  }

  async function confirmTestReset() {
    if (!apiBase || !resetPreview) return;
    const extras = resetPreview.extra_counts || {};
    const confirmed = window.confirm(
      `테스트 데이터 초기화\n\n` +
        `삭제: PDF ${resetPreview.document_count} · ZIP ${resetPreview.zip_count}` +
        ` · 발주 ${extras.orders ?? 0} · export ${extras.exports ?? 0}\n` +
        `보존: 거래처 alias · product-field-memory · 옵션 매칭 규칙 · 설정 · OCR 모델\n\n` +
        `storage 전체 삭제는 하지 않습니다. 계속할까요?`,
    );
    if (!confirmed) return;
    setResetBusy(true);
    setResetError("");
    try {
      const response = await fetch(`${apiBase}/api/system/test-reset`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirm: true }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const result = (await response.json()) as TestResetResult;
      setResetPreview(null);
      const failCount = result.failures?.length || 0;
      setResetNotice(
        failCount
          ? `부분 초기화: PDF ${result.purged_document_count ?? 0} · 실패 ${failCount}건`
          : `테스트 데이터 초기화 완료 · PDF ${result.purged_document_count ?? 0} · ZIP ${result.purged_zip_count ?? 0}`,
      );
      await onTestResetComplete?.();
    } catch (error) {
      setResetError(error instanceof Error ? error.message : "테스트 초기화 실패");
    } finally {
      setResetBusy(false);
    }
  }

  return (
    <section className="wb">
      <header className="wb-header">
        <div className="wb-crumb">
          <span>설정</span>
        </div>
        <div className="wb-header-row">
          <div>
            <h1>설정</h1>
            <p>Local-first · 이 PC에서만 실행·보관합니다. 로그인/클라우드 OCR은 없습니다.</p>
          </div>
          <button
            type="button"
            className="wb-danger-btn"
            disabled={resetBusy || !apiBase}
            onClick={() => void openResetPreview()}
          >
            테스트 데이터 초기화
          </button>
        </div>
      </header>

      <div className="wb-danger-banner" role="note">
        <strong>테스트용</strong>
        <span>
          업무 테스트 데이터(장끼·발주 업로드·OCR·입고 결과·export)만 지웁니다. 거래처 alias·상품/옵션 학습·설정·모델은
          유지합니다.
        </span>
      </div>

      {resetError ? (
        <p className="wb-alert is-error" role="alert">
          {resetError}
        </p>
      ) : null}
      {resetNotice ? <p className="wb-alert is-info">{resetNotice}</p> : null}

      {resetPreview ? (
        <div className="wb-card wb-purge-card">
          <header className="wb-card-head">
            <h2>초기화 대상 확인</h2>
            <small>
              PDF {resetPreview.document_count} · ZIP {resetPreview.zip_count}
              {resetPreview.extra_counts
                ? ` · 발주 ${resetPreview.extra_counts.orders ?? 0} · pipeline ${resetPreview.extra_counts.pipelines ?? 0}`
                : ""}
            </small>
          </header>
          <div className="wb-purge-cols">
            <div>
              <h3>삭제</h3>
              <ul>
                {resetPreview.will_delete.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>
            <div>
              <h3>보존</h3>
              <ul>
                {resetPreview.will_preserve.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>
          </div>
          <div className="wb-row-actions">
            <button
              type="button"
              className="wb-link-btn"
              disabled={resetBusy}
              onClick={() => setResetPreview(null)}
            >
              취소
            </button>
            <button
              type="button"
              className="wb-danger-btn"
              disabled={resetBusy}
              onClick={() => void confirmTestReset()}
            >
              {resetBusy ? "초기화 중…" : "최종 확인 후 초기화"}
            </button>
          </div>
        </div>
      ) : null}

      <div className="wb-card">
        <ul className="wb-settings-list">
          <li>
            <strong>실행 방식</strong>
            <p>
              portable ZIP(v0.2) 기준: 번들 Python·Node·PaddleOCR로 FastAPI(:18000) + UI(:3000)을 기동합니다. 외부
              서버에 OCR을 올리지 않습니다.
            </p>
          </li>
          <li>
            <strong>데이터 저장</strong>
            <p>
              장끼·발주·결과 파일은 로컬 `backend/storage`에 보관됩니다. 발주 원본·OCR JSON은 덮어쓰지 않습니다.
              업데이트 시 storage는 보존합니다.
            </p>
          </li>
          <li>
            <strong>브랜드(표시 이름)</strong>
            <p>
              사이드바에 보이는 로컬 라벨입니다. API/폴더 분리는 아직 없습니다. 브랜드별 완전 분리가 필요하면 지금은
              설치 폴더를 둘로 나누거나, 이후 storage/브랜드ID/ 로컬 파티션을 적용합니다.
            </p>
            <div className="wb-form-row" style={{ marginTop: 10, gridTemplateColumns: "1fr auto" }}>
              <label>
                이 PC / 브랜드 표시명
                <input value={brandLabel} onChange={(event) => setBrandLabel(event.target.value)} />
              </label>
              <button type="button" className="wb-btn wb-btn-primary" onClick={saveBrandLabel}>
                저장
              </button>
            </div>
            {savedNotice ? <p className="wb-hint">{savedNotice}</p> : null}
          </li>
          <li>
            <strong>향후 쇼핑몰 관리 플랫폼</strong>
            <p>
              Vercel 통합 관리 사이트와는 내보내기 파일·스키마로만 연결합니다. 이 프로그램 자체를 온라인 서비스로
              바꾸지 않습니다.
            </p>
          </li>
        </ul>
      </div>
    </section>
  );
}
