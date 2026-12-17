"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { ChangeEvent } from "react";
import { exportDateStamp } from "../lib/api";

type OrderInfo = {
  order_id: string;
  filename: string;
  row_count: number;
};

type AliasEntry = {
  entry_id: string;
  order_supplier: string;
  aliases: string[];
  status: "confirmed" | "review_required";
  reasons?: string[];
};

type MatchItem = {
  match_id: string;
  status: "matched" | "review_required" | "unmatched";
  reasons: string[];
  order_row: {
    excel_row: number;
    barcode: string | null;
    supplier: string | null;
    product_name: string | null;
    option: string | null;
    order_qty: number | null;
    missing_qty: number | null;
  } | null;
  ocr_product: {
    document_id: string;
    row_id: string;
    supplier?: string | null;
    product_name: string | null;
    color: string | null;
    size: string | null;
    quantity: number | string | null;
    row_type: string;
  } | null;
  candidate_order_rows?: Array<{
    excel_row: number;
    supplier: string | null;
    product_name: string | null;
    option: string | null;
    order_qty: number | null;
  }>;
  candidate_ocr_products: Array<{
    document_id: string;
    row_id: string;
    product_name: string | null;
    color: string | null;
    size: string | null;
    quantity: number | string | null;
  }>;
};

type MatchRun = {
  match_run_id: string;
  order_id: string;
  match_direction?: string;
  summary: {
    order_rows: number;
    matched: number;
    review_required: number;
    unmatched: number;
    unmatched_ocr: number;
    pending_ocr_not_ready: number;
    janggi_usable_rows?: number;
    janggi_linked_to_order?: number;
    janggi_order_link_rate?: number | null;
    order_rows_not_in_janggi?: number;
  };
  matches: MatchItem[];
  order_rows_not_in_janggi?: Array<{
    supplier?: string | null;
    product_name?: string | null;
    option?: string | null;
  }>;
  unmatched_ocr_products: Array<{
    document_id: string;
    row_id: string;
    supplier: string | null;
    product_name: string | null;
    color: string | null;
    size: string | null;
    quantity: number | string | null;
  }>;
};

type ReceivingLine = {
  match_id: string;
  supplier: string | null;
  product_name: string | null;
  option: string | null;
  order_qty: number;
  received_qty: number | null;
  missing_qty: number | null;
  exchange_qty: number;
  process_status: string;
  review_required: boolean;
  include_in_receiving_csv: boolean;
  reasons: string[];
};

type ReceivingRun = {
  receiving_run_id: string;
  match_run_id: string;
  lines: ReceivingLine[];
  exchange_deductions: Array<{
    supplier: string | null;
    product_name: string | null;
    option: string | null;
    quantity: number;
  }>;
  misong_review_suppliers: Array<{
    supplier: string | null;
    item: string;
    reason: string;
    action: string;
  }>;
  summary: {
    line_count: number;
    receivable_lines: number;
    review_required_lines: number;
    received_qty_total: number;
    missing_qty_total: number;
    exchange_count: number;
    misong_review_supplier_count: number;
  };
};

type ExportMeta = {
  export_id: string;
  summary: {
    finalized: boolean;
    received_qty_total: number;
    missing_qty_total: number;
    exchange_count: number;
    misong_review_supplier_count: number;
    auto_matched: number;
    user_review_required: number;
  };
};

export type ReceivingWorkflowStatus = {
  hasOrder: boolean;
  matched: boolean;
  calculated: boolean;
  exported: boolean;
  reviewNeeded: boolean;
};

type Props = {
  apiBase: string;
  documentIds: string[];
  onStatusChange?: (status: ReceivingWorkflowStatus) => void;
};

async function responseMessage(response: Response): Promise<string> {
  const body = await response.json().catch(() => null);
  return typeof body?.detail === "string"
    ? body.detail
    : `요청에 실패했습니다 (${response.status}).`;
}

export default function ReceivingWorkflow({ apiBase, documentIds, onStatusChange }: Props) {
  const orderInput = useRef<HTMLInputElement>(null);
  const [orders, setOrders] = useState<OrderInfo[]>([]);
  const [selectedOrderId, setSelectedOrderId] = useState<string>("");
  const [aliases, setAliases] = useState<AliasEntry[]>([]);
  const [orderSupplierInput, setOrderSupplierInput] = useState("블랙바나나");
  const [aliasInput, setAliasInput] = useState("Black Banana");
  const [matchRun, setMatchRun] = useState<MatchRun | null>(null);
  const [receiving, setReceiving] = useState<ReceivingRun | null>(null);
  const [exportMeta, setExportMeta] = useState<ExportMeta | null>(null);
  const [filter, setFilter] = useState<"all" | "review" | "matched" | "unmatched">("review");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function loadOrders() {
    const response = await fetch(`${apiBase}/api/orders`);
    if (!response.ok) throw new Error(await responseMessage(response));
    const data = (await response.json()) as OrderInfo[];
    setOrders(data);
    if (!selectedOrderId && data[0]) setSelectedOrderId(data[0].order_id);
  }

  async function loadAliases() {
    const response = await fetch(`${apiBase}/api/supplier-aliases`);
    if (!response.ok) throw new Error(await responseMessage(response));
    const data = (await response.json()) as { entries: AliasEntry[] };
    setAliases(data.entries ?? []);
  }

  useEffect(() => {
    void Promise.all([loadOrders(), loadAliases()]).catch((loadError) => {
      setError(loadError instanceof Error ? loadError.message : "초기 데이터를 불러오지 못했습니다.");
    });
  }, [apiBase]);

  useEffect(() => {
    onStatusChange?.({
      hasOrder: orders.length > 0,
      matched: Boolean(matchRun),
      calculated: Boolean(receiving),
      exported: Boolean(exportMeta),
      reviewNeeded: Boolean(
        (matchRun && (matchRun.summary.review_required > 0 || matchRun.summary.unmatched > 0))
        || (receiving && receiving.summary.review_required_lines > 0)
        || aliases.some((item) => item.status === "review_required"),
      ),
    });
  }, [orders, matchRun, receiving, exportMeta, aliases, onStatusChange]);

  const visibleMatches = useMemo(() => {
    const rows = matchRun?.matches ?? [];
    return rows.filter((item) => {
      if (filter === "all") return true;
      if (filter === "matched") return item.status === "matched";
      if (filter === "unmatched") return item.status === "unmatched";
      return item.status === "review_required" || item.status === "unmatched";
    });
  }, [matchRun, filter]);

  async function uploadOrder(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setBusy("upload-order");
    setError("");
    setNotice("");
    try {
      const formData = new FormData();
      formData.append("file", file);
      const response = await fetch(`${apiBase}/api/orders`, { method: "POST", body: formData });
      if (!response.ok) throw new Error(await responseMessage(response));
      const info = (await response.json()) as OrderInfo;
      await loadOrders();
      setSelectedOrderId(info.order_id);
      setNotice(`1단계 완료 · 발주 엑셀 업로드: ${info.filename} (${info.row_count}행)`);
    } catch (uploadError) {
      setError(uploadError instanceof Error ? uploadError.message : "발주 업로드 실패");
    } finally {
      setBusy(null);
    }
  }

  async function saveAlias() {
    setBusy("alias");
    setError("");
    setNotice("");
    try {
      const response = await fetch(`${apiBase}/api/supplier-aliases`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          order_supplier: orderSupplierInput,
          alias: aliasInput,
          confirm: true,
        }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = (await response.json()) as { status: string; entries: AliasEntry[]; conflicts?: unknown[] };
      setAliases(data.entries ?? []);
      if (data.status === "review_required") {
        setNotice("별칭 충돌 · 사용자 확인 대상으로 저장했습니다. 다른 거래처와 자동 병합하지 않습니다.");
      } else {
        setNotice(`거래처 별칭 저장: ${orderSupplierInput} ↔ ${aliasInput}`);
      }
    } catch (aliasError) {
      setError(aliasError instanceof Error ? aliasError.message : "별칭 저장 실패");
    } finally {
      setBusy(null);
    }
  }

  async function runMatch() {
    if (!selectedOrderId) {
      setError("발주 엑셀을 선택하세요.");
      return;
    }
    setBusy("match");
    setError("");
    setNotice("");
    setReceiving(null);
    setExportMeta(null);
    try {
      const response = await fetch(`${apiBase}/api/orders/match`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          order_id: selectedOrderId,
          document_ids: documentIds.length ? documentIds : null,
        }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = (await response.json()) as MatchRun;
      setMatchRun(data);
      setNotice(
        `6단계 완료 · 장끼→발주 연결 ${data.summary.matched} · 검수 ${data.summary.review_required} · 미연결 ${data.summary.unmatched}`,
      );
    } catch (matchError) {
      setError(matchError instanceof Error ? matchError.message : "발주 대조 실패");
    } finally {
      setBusy(null);
    }
  }

  async function applyOverride(
    matchId: string,
    payload: { ocr_document_id?: string; ocr_row_id?: string; order_excel_row?: number },
  ) {
    if (!matchRun) return;
    setBusy(`override-${matchId}`);
    setError("");
    try {
      const response = await fetch(
        `${apiBase}/api/orders/match/${matchRun.match_run_id}/items/${matchId}`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        },
      );
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = (await response.json()) as MatchRun;
      setMatchRun(data);
      setReceiving(null);
      setExportMeta(null);
      setNotice("수동 연결 저장 · 미송/교환 계산을 다시 실행하세요.");
    } catch (overrideError) {
      setError(overrideError instanceof Error ? overrideError.message : "수동 연결 실패");
    } finally {
      setBusy(null);
    }
  }

  async function runReceiving() {
    if (!matchRun) return;
    setBusy("receiving");
    setError("");
    setExportMeta(null);
    try {
      const response = await fetch(`${apiBase}/api/receiving/calculate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ match_run_id: matchRun.match_run_id }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = (await response.json()) as ReceivingRun;
      setReceiving(data);
      setNotice(
        `7단계 완료 · CSV대상 ${data.summary.receivable_lines} · 확인필요 ${data.summary.review_required_lines} · 교환 ${data.summary.exchange_count}`,
      );
    } catch (calcError) {
      setError(calcError instanceof Error ? calcError.message : "입고 계산 실패");
    } finally {
      setBusy(null);
    }
  }

  async function runExport() {
    if (!receiving) return;
    setBusy("export");
    setError("");
    try {
      const response = await fetch(`${apiBase}/api/receiving/export`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ receiving_run_id: receiving.receiving_run_id }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = (await response.json()) as ExportMeta;
      setExportMeta(data);
      setNotice(
        data.summary.finalized
          ? "8단계 완료 · 최종 파일 생성 (전체 확정)"
          : "8단계 완료 · 최종 파일 생성 (확인 필요 항목은 입고 CSV 제외)",
      );
    } catch (exportError) {
      setError(exportError instanceof Error ? exportError.message : "결과 파일 생성 실패");
    } finally {
      setBusy(null);
    }
  }

  function downloadUrl(kind: string): string {
    if (!exportMeta) return "#";
    return `${apiBase}/api/receiving/exports/${exportMeta.export_id}/${kind}`;
  }

  return (
    <section className="receiving-workflow" aria-label="발주 대조 및 입고 결과" id="receiving-workflow">
      <header className="ocr-review-header">
        <div>
          <p className="eyebrow">STEPS 6–8</p>
          <h3>발주 대조 · 미송/교환 · 결과 파일</h3>
          <p className="ocr-review-subtitle">
            1–5단계는 위쪽(발주·PDF·OCR·검수·거래처 확정)에서 진행합니다. 원본 발주/OCR은 보존됩니다.
          </p>
        </div>
      </header>

      <div className="alias-panel">
        <div className="analysis-section-heading">
          <div>
            <h4>거래처명 별칭</h4>
            <small>검수명과 발주 공급처명을 한 번 연결하면 다음에도 재사용 · 충돌 시 자동 병합 안 함</small>
          </div>
        </div>
        <div className="receiving-controls">
          <label>
            발주 공급처명
            <input
              value={orderSupplierInput}
              onChange={(event) => setOrderSupplierInput(event.target.value)}
              placeholder="예: 블랙바나나"
            />
          </label>
          <label>
            검수/OCR 거래처 별칭
            <input
              value={aliasInput}
              onChange={(event) => setAliasInput(event.target.value)}
              placeholder="예: Black Banana"
            />
          </label>
          <button
            className="upload-button"
            disabled={busy !== null || !orderSupplierInput.trim() || !aliasInput.trim()}
            onClick={() => void saveAlias()}
            type="button"
          >
            {busy === "alias" ? "저장 중..." : "별칭 연결 저장"}
          </button>
        </div>
        {aliases.length ? (
          <ul className="alias-list">
            {aliases.map((entry) => (
              <li key={entry.entry_id} className={entry.status === "review_required" ? "is-review" : ""}>
                <strong>{entry.order_supplier}</strong>
                <span>↔ {(entry.aliases || []).join(", ") || "(동일 표기)"}</span>
                <small>{entry.status === "confirmed" ? "확정" : "확인 필요"}</small>
              </li>
            ))}
          </ul>
        ) : (
          <p className="ocr-review-subtitle">저장된 별칭 없음</p>
        )}
      </div>

      <div className="receiving-controls">
        <button
          className="upload-button"
          disabled={busy !== null}
          onClick={() => orderInput.current?.click()}
          type="button"
        >
          {busy === "upload-order" ? "업로드 중..." : "1. 발주 엑셀 업로드"}
        </button>
        <input
          accept=".xlsx,.xlsm,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
          hidden
          onChange={(event) => void uploadOrder(event)}
          ref={orderInput}
          type="file"
        />
        <label>
          발주 선택
          <select
            disabled={busy !== null || orders.length === 0}
            onChange={(event) => setSelectedOrderId(event.target.value)}
            value={selectedOrderId}
          >
            {orders.length === 0 ? <option value="">업로드된 발주 없음</option> : null}
            {orders.map((order) => (
              <option key={order.order_id} value={order.order_id}>
                {order.filename} ({order.row_count}행)
              </option>
            ))}
          </select>
        </label>
        <button
          className="primary-button"
          disabled={busy !== null || !selectedOrderId}
          onClick={() => void runMatch()}
          type="button"
        >
          {busy === "match" ? "대조 중..." : "6. 발주 엑셀 대조"}
        </button>
        <button
          className="upload-button"
          disabled={busy !== null || !matchRun}
          onClick={() => void runReceiving()}
          type="button"
        >
          {busy === "receiving" ? "계산 중..." : "7. 미송/교환 확인"}
        </button>
        <button
          className="apply-button"
          disabled={busy !== null || !receiving}
          onClick={() => void runExport()}
          type="button"
        >
          {busy === "export" ? "생성 중..." : "8. 결과 파일 생성"}
        </button>
      </div>

      {error ? <p className="analysis-error" role="alert">{error}</p> : null}
      {notice ? <p className="analysis-notice">{notice}</p> : null}

      {matchRun ? (
        <div className="analysis-stats" aria-label="대조 요약">
          <div><small>장끼 사용 가능</small><strong>{matchRun.summary.janggi_usable_rows ?? matchRun.summary.matched + matchRun.summary.review_required + matchRun.summary.unmatched}</strong></div>
          <div><small>장끼→발주 연결</small><strong>{matchRun.summary.janggi_linked_to_order ?? matchRun.summary.matched}</strong></div>
          <div className="needs-review"><small>연결 검수</small><strong>{matchRun.summary.review_required}</strong></div>
          <div><small>장끼 미연결</small><strong>{matchRun.summary.unmatched}</strong></div>
          <div><small>발주만 있는 행</small><strong>{matchRun.summary.order_rows_not_in_janggi ?? 0}</strong></div>
          <div><small>미확정 장끼</small><strong>{matchRun.summary.pending_ocr_not_ready}</strong></div>
        </div>
      ) : null}

      {matchRun ? (
        <div className="receiving-match-panel">
          <div className="analysis-section-heading results-heading">
            <div>
              <h4>장끼→발주 연결 결과</h4>
              <small>장끼 행이 출발점입니다. 유사·옵션 불일치는 자동 확정하지 않습니다</small>
            </div>
            <div className="analysis-filters" role="group" aria-label="매칭 필터">
              {([
                ["review", "검수/미매칭"],
                ["matched", "매칭"],
                ["unmatched", "미매칭"],
                ["all", "전체"],
              ] as const).map(([value, label]) => (
                <button
                  aria-pressed={filter === value}
                  className={filter === value ? "is-active" : ""}
                  key={value}
                  onClick={() => setFilter(value)}
                  type="button"
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="receiving-table-wrap">
            <table className="receiving-table">
              <thead>
                <tr>
                  <th>상태</th>
                  <th>거래처</th>
                  <th>장끼 상품</th>
                  <th>장끼 옵션</th>
                  <th>수량</th>
                  <th>연결 발주</th>
                  <th>수동 연결</th>
                </tr>
              </thead>
              <tbody>
                {visibleMatches.map((item) => (
                  <tr key={item.match_id} className={item.status !== "matched" ? "is-review" : ""}>
                    <td>{item.status}</td>
                    <td>{item.ocr_product?.supplier ?? item.order_row?.supplier ?? "—"}</td>
                    <td>{item.ocr_product?.product_name ?? "—"}</td>
                    <td>
                      {item.ocr_product
                        ? `${item.ocr_product.color ?? ""}/${item.ocr_product.size ?? ""}`
                        : "—"}
                    </td>
                    <td>{item.ocr_product?.quantity ?? "—"}</td>
                    <td>
                      {item.order_row
                        ? `${item.order_row.product_name} / ${item.order_row.option} × ${item.order_row.order_qty ?? "—"}`
                        : "—"}
                    </td>
                    <td>
                      {(item.candidate_order_rows?.length ?? 0) > 0 ? (
                        <select
                          disabled={busy !== null}
                          defaultValue=""
                          onChange={(event) => {
                            const excelRow = Number(event.target.value);
                            if (Number.isFinite(excelRow) && excelRow > 0) {
                              void applyOverride(item.match_id, { order_excel_row: excelRow });
                            }
                          }}
                        >
                          <option value="">발주 후보 선택</option>
                          {item.candidate_order_rows?.map((candidate) => (
                            <option key={candidate.excel_row} value={candidate.excel_row}>
                              {candidate.product_name} / {candidate.option} × {candidate.order_qty}
                            </option>
                          ))}
                        </select>
                      ) : item.candidate_ocr_products.length ? (
                        <select
                          disabled={busy !== null}
                          defaultValue=""
                          onChange={(event) => {
                            const [documentId, rowId] = event.target.value.split("::");
                            if (documentId && rowId) {
                              void applyOverride(item.match_id, {
                                ocr_document_id: documentId,
                                ocr_row_id: rowId,
                              });
                            }
                          }}
                        >
                          <option value="">후보 선택</option>
                          {item.candidate_ocr_products.map((candidate) => (
                            <option
                              key={`${candidate.document_id}:${candidate.row_id}`}
                              value={`${candidate.document_id}::${candidate.row_id}`}
                            >
                              {candidate.product_name} / {candidate.color}/{candidate.size} × {candidate.quantity}
                            </option>
                          ))}
                        </select>
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {(matchRun.order_rows_not_in_janggi?.length ?? 0) > 0 ? (
            <div className="receiving-side-list">
              <h4>장끼에 없는 발주 행 (자동 오류 아님)</h4>
              <ul>
                {matchRun.order_rows_not_in_janggi?.slice(0, 30).map((item, index) => (
                  <li key={`${item.supplier}-${item.product_name}-${index}`}>
                    [{item.supplier}] {item.product_name} / {item.option}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {matchRun.unmatched_ocr_products.length ? (
            <div className="receiving-side-list">
              <h4>발주에 연결되지 않은 장끼 상품</h4>
              <ul>
                {matchRun.unmatched_ocr_products.slice(0, 30).map((item) => (
                  <li key={`${item.document_id}:${item.row_id}`}>
                    [{item.supplier}] {item.product_name} / {item.color}/{item.size} × {item.quantity}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}

      {receiving ? (
        <div className="receiving-calc-panel">
          <div className="analysis-stats" aria-label="입고 계산 요약">
            <div><small>정상 입고</small><strong>{receiving.summary.received_qty_total}</strong></div>
            <div><small>미송 합계</small><strong>{receiving.summary.missing_qty_total}</strong></div>
            <div><small>교환 건수</small><strong>{receiving.summary.exchange_count}</strong></div>
            <div className="needs-review"><small>확인 필요</small><strong>{receiving.summary.review_required_lines}</strong></div>
            <div><small>CSV 반영</small><strong>{receiving.summary.receivable_lines}</strong></div>
          </div>

          {receiving.misong_review_suppliers.length ? (
            <div className="receiving-side-list">
              <h4>미송확인 거래처 (발주수량 있음 · 장끼 없음)</h4>
              <pre className="receiving-misong-copy">
                {receiving.misong_review_suppliers
                  .map((item) => item.supplier)
                  .filter(Boolean)
                  .join("\n")}
              </pre>
            </div>
          ) : null}

          {receiving.exchange_deductions.length ? (
            <div className="receiving-side-list">
              <h4>교환차감리스트 미리보기</h4>
              <ul>
                {receiving.exchange_deductions.map((item, index) => (
                  <li key={`${item.supplier}-${item.product_name}-${index}`}>
                    [{item.supplier}] {item.product_name} / {item.option} × {item.quantity}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          <div className="receiving-table-wrap">
            <table className="receiving-table">
              <thead>
                <tr>
                  <th>거래처</th>
                  <th>상품</th>
                  <th>옵션</th>
                  <th>발주</th>
                  <th>입고</th>
                  <th>미송</th>
                  <th>상태</th>
                  <th>CSV</th>
                </tr>
              </thead>
              <tbody>
                {receiving.lines.slice(0, 80).map((line) => (
                  <tr key={line.match_id} className={line.review_required ? "is-review" : ""}>
                    <td>{line.supplier}</td>
                    <td>{line.product_name}</td>
                    <td>{line.option}</td>
                    <td>{line.order_qty}</td>
                    <td>{line.received_qty ?? "—"}</td>
                    <td>{line.missing_qty ?? "—"}</td>
                    <td>{line.process_status}</td>
                    <td>{line.include_in_receiving_csv ? "Y" : "N"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {exportMeta ? (
        <div className="receiving-exports">
          <h4>결과 파일 다운로드</h4>
          <div className="receiving-export-links">
            <a href={downloadUrl("receiving_csv")}>{`입고엑셀${exportDateStamp()}.csv`}</a>
            <a href={downloadUrl("complete_xlsx")}>{`완료엑셀${exportDateStamp()}.xlsx`}</a>
            <a href={downloadUrl("summary_json")}>처리결과요약.json</a>
          </div>
          <p className="ocr-review-subtitle">
            셀메이트 입고 CSV는 바코드번호·입고수량만 포함 · 확정 완료: {exportMeta.summary.finalized ? "예" : "아니오"}
          </p>
        </div>
      ) : null}
    </section>
  );
}
