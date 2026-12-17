"use client";

import Image from "next/image";
import { useEffect, useMemo, useState } from "react";

type Dpi = 200 | 300 | 400;
type OcrSource = "rendered" | "processed";
type RowStatus = "candidate" | "non_product" | "uncertain";
type FieldStatus = "extracted" | "uncertain" | "missing";
type FieldName = "product_name" | "color" | "size" | "quantity";
type RowType = "sale" | "return" | "exchange" | "unknown";
type Decision = "auto_confirmable" | "review_required" | "blocked";
type UserStatus = "unreviewed" | "edited" | "confirmed";
type Filter = "all" | "review" | "confirmed" | RowType;

type ParsedField = {
  value: string | number | null;
  status: FieldStatus;
  reasons: string[];
};

type BandLinkEvidence = {
  primary_row_id?: string;
  absorbed_row_id?: string;
  primary_text?: string;
  absorbed_text?: string;
  reason?: string;
};

type OptionSplitInfo = {
  ocr_raw?: string;
  product_name?: string | null;
  color?: string | null;
  size?: string | null;
  confidence?: "high" | "medium" | "low" | string;
  method?: string;
  reasons?: string[];
  candidates?: Array<Record<string, unknown>>;
  repaired?: boolean;
  remembered_color_rule?: string | null;
};

type ProductRow = {
  row_id: string;
  raw_texts: string[];
  combined_text: string;
  row_candidate_status: RowStatus;
  fields: Partial<Record<FieldName, ParsedField>> | null;
  row_type: RowType;
  decision: Decision;
  review_required: boolean;
  review_reasons: string[];
  user_status: UserStatus;
  edited: boolean;
  confirmed: boolean;
  linked_band_row_ids?: string[];
  band_link_evidence?: BandLinkEvidence[];
  extraction_confidence?: string | null;
  option_split?: OptionSplitInfo | null;
  circled_receive?: boolean | null;
};

type ReviewView = {
  run_id: string;
  document_id: string;
  filename: string | null;
  supplier_display_name: string | null;
  supplier_status: "uncertain" | "confirmed";
  supplier_review_required: boolean;
  kamjangkong_red_pen_mode?: boolean;
  page: number;
  dpi: Dpi;
  source: OcrSource;
  image_width: number | null;
  image_height: number | null;
  product_row_candidate_count: number;
  review_required_row_count: number;
  blocked_row_count: number;
  sale_row_count: number;
  return_row_count: number;
  exchange_row_count: number;
  confirmed_row_count: number;
  pending_row_count: number;
  edited_row_count: number;
  rows: ProductRow[];
};

type ManualOrderRow = {
  excel_row: number;
  barcode?: string | null;
  supplier?: string | null;
  product_name?: string | null;
  option?: string | null;
  order_qty?: number | null;
  missing_qty?: number | null;
  received_qty?: number | null;
  linked_to_ocr?: boolean | null;
  needs_manual?: boolean | null;
  input_received?: string;
  input_missing?: string;
};

type OptionCandidate = {
  excel_row?: number;
  product_name?: string | null;
  option?: string | null;
  order_color?: string | null;
  order_size?: string | null;
  order_qty?: number | null;
  score?: number;
  reasons?: string[];
  remembered_rule?: boolean;
  product_code_match?: boolean;
  matched_product_code?: string | null;
};

type PipelineSnapshot = {
  pipeline_id?: string;
  summary?: Record<string, unknown>;
  exceptions?: Array<Record<string, unknown>>;
  csv_skipped?: Array<Record<string, unknown>>;
  match_run_id?: string;
  receiving_run_id?: string;
  exceptions_synced_at?: string;
  match_linked?: boolean;
  linked_document_id?: string;
  linked_row_id?: string;
};

type Props = {
  apiBase: string;
  documentId: string | null;
  filename: string | null;
  pageNumber: number;
  zoom: number;
  initialRowId?: string;
  orderId?: string | null;
  pipelineId?: string | null;
  matchRunId?: string | null;
  onInitialPage: (pageNumber: number) => void;
  onRowConfirmed?: (rowId: string, pipeline?: PipelineSnapshot | null) => void;
  onDocumentReviewComplete?: () => void;
};

const FIELD_LABELS: Record<FieldName, string> = {
  product_name: "상품명",
  color: "색상",
  size: "사이즈",
  quantity: "수량",
};
const FIELD_NAMES = Object.keys(FIELD_LABELS) as FieldName[];

async function responseMessage(response: Response): Promise<string> {
  const body = await response.json().catch(() => null);
  return typeof body?.detail === "string"
    ? body.detail
    : `요청에 실패했습니다 (${response.status}).`;
}

function rowTypeLabel(rowType: RowType): string {
  if (rowType === "sale") return "판매";
  if (rowType === "return") return "반품";
  if (rowType === "exchange") return "교환";
  return "미확정";
}

function decisionLabel(decision: Decision): string {
  if (decision === "auto_confirmable") return "확정 가능";
  if (decision === "blocked") return "처리 불가";
  return "검수 필요";
}

export default function OcrProductReview({
  apiBase,
  documentId,
  filename,
  pageNumber,
  zoom,
  initialRowId,
  orderId,
  pipelineId,
  matchRunId,
  onInitialPage,
  onRowConfirmed,
  onDocumentReviewComplete,
}: Props) {
  const [view, setView] = useState<ReviewView | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [selectedRowId, setSelectedRowId] = useState<string | null>(initialRowId || null);
  const [filter, setFilter] = useState<Filter>("review");
  const [supplierInput, setSupplierInput] = useState("");
  const [draft, setDraft] = useState({
    product_name: "",
    color: "",
    size: "",
    quantity: "",
    row_type: "unknown" as RowType,
  });
  const [failedImageUrl, setFailedImageUrl] = useState<string | null>(null);
  const [optionCandidates, setOptionCandidates] = useState<OptionCandidate[]>([]);
  const [optionSuggestMode, setOptionSuggestMode] = useState<"similar" | "supplier_catalog" | "">("");
  const [optionSearch, setOptionSearch] = useState("");
  const [browseAllOptions, setBrowseAllOptions] = useState(false);
  const [optionSuggestBusy, setOptionSuggestBusy] = useState(false);
  const [extractedProductCode, setExtractedProductCode] = useState<{
    raw?: string | null;
    normalized?: string | null;
  } | null>(null);
  const [linkedOptionLabel, setLinkedOptionLabel] = useState("");
  const [linkedExcelRow, setLinkedExcelRow] = useState<number | null>(null);
  const [doneNotice, setDoneNotice] = useState(false);
  const [janggiOption, setJanggiOption] = useState({ color: "", size: "" });
  const [pendingOptionMap, setPendingOptionMap] = useState<{
    color?: { janggi: string; order: string };
    size?: { janggi: string; order: string };
  }>({});
  const [circledReceive, setCircledReceive] = useState<boolean | null>(null);
  const [manualOrderRows, setManualOrderRows] = useState<ManualOrderRow[]>([]);
  const [manualBusy, setManualBusy] = useState(false);
  const DEFAULT_ZOOM = 70;

  const isKamjangkong = Boolean(
    view?.supplier_display_name && String(view.supplier_display_name).includes("깜장콩"),
  );
  const ocrEmpty = Boolean(view && (view.product_row_candidate_count || 0) === 0);
  const showManualOrderQty = Boolean(view && orderId && ocrEmpty);
  const absentManualRows = useMemo(
    () => manualOrderRows.filter((row) => row.needs_manual === true),
    [manualOrderRows],
  );
  const showAbsentOrderManual = Boolean(
    view && orderId && matchRunId && !ocrEmpty && absentManualRows.length > 0,
  );
  const initialZoomPercent = zoom <= 3 ? Math.max(zoom, 0.25) * 100 : zoom;
  const [zoomPercent, setZoomPercent] = useState(() =>
    Math.min(300, Math.max(25, Math.round(initialZoomPercent || DEFAULT_ZOOM))),
  );

  function adjustZoom(delta: number) {
    setZoomPercent((current) => Math.min(300, Math.max(25, current + delta)));
  }

  function pendingReviewRows(rows: ProductRow[]): ProductRow[] {
    return rows.filter(
      (row) =>
        row.row_candidate_status === "candidate" &&
        !row.confirmed &&
        (row.review_required || row.user_status !== "confirmed"),
    );
  }

  async function loadReview(targetDocumentId: string) {
    setLoading(true);
    setError("");
    setFailedImageUrl(null);
    try {
      // Ensure page image exists for split-view PDF preview (idempotent if already rendered).
      await fetch(`${apiBase}/api/pdfs/${targetDocumentId}/render?dpi=200`, { method: "POST" });
      const query = new URLSearchParams({
        dpi: "200",
        source: "rendered",
        page_number: String(pageNumber),
      });
      const response = await fetch(`${apiBase}/api/ocr/reviews/${targetDocumentId}?${query}`);
      if (!response.ok) throw new Error(await responseMessage(response));
      const result = (await response.json()) as ReviewView;
      setView(result);
      setSupplierInput(result.supplier_display_name ?? "");
      onInitialPage(result.page || 1);
      const pending = pendingReviewRows(result.rows);
      const initial =
        (initialRowId
          ? result.rows.find((row) => row.row_id === initialRowId)
          : null)
        ?? pending[0]
        ?? result.rows.find((row) => row.row_candidate_status === "candidate")
        ?? null;
      setSelectedRowId(initial?.row_id ?? null);
      setDoneNotice(pending.length === 0);
    } catch (loadError) {
      setView(null);
      setError(loadError instanceof Error ? loadError.message : "검수 데이터를 불러오지 못했습니다.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (!documentId) {
      setView(null);
      setError("");
      setNotice("");
      return;
    }
    void loadReview(documentId);
  }, [apiBase, documentId, pageNumber]);

  const selectedRow = view?.rows.find((row) => row.row_id === selectedRowId) ?? null;

  useEffect(() => {
    if (!selectedRow || selectedRow.row_candidate_status !== "candidate") return;
    const color = String(selectedRow.fields?.color?.value ?? "");
    const size = String(selectedRow.fields?.size?.value ?? "");
    setDraft({
      product_name: String(selectedRow.fields?.product_name?.value ?? ""),
      color,
      size,
      quantity:
        selectedRow.fields?.quantity?.value === null || selectedRow.fields?.quantity?.value === undefined
          ? ""
          : String(selectedRow.fields.quantity.value),
      row_type: selectedRow.row_type ?? "unknown",
    });
    setJanggiOption({ color, size });
    setPendingOptionMap({});
    setLinkedOptionLabel("");
    setLinkedExcelRow(null);
    setBrowseAllOptions(false);
    setOptionSearch("");
    setCircledReceive(
      typeof selectedRow.circled_receive === "boolean" ? selectedRow.circled_receive : null,
    );
  }, [selectedRowId, selectedRow?.row_id, selectedRow?.user_status, selectedRow?.circled_receive]);

  useEffect(() => {
    // Auto-accepted rows are confirmed=true but still need order linking in exception review.
    // Only skip suggestions after the operator confirmed, or when an option is already linked.
    const operatorDone = selectedRow?.user_status === "confirmed";
    if (!selectedRow || operatorDone || linkedExcelRow != null) {
      setOptionCandidates([]);
      return;
    }
    // Always use the latest edited draft — never stale OCR field values.
    const handle = window.setTimeout(() => {
      void loadOptionSuggestions({
        product_name: draft.product_name,
        color: draft.color,
        size: draft.size,
        quantity: draft.quantity,
        row_type: draft.row_type,
      });
    }, 250);
    return () => window.clearTimeout(handle);
  }, [
    selectedRowId,
    selectedRow?.user_status,
    linkedExcelRow,
    orderId,
    view?.supplier_display_name,
    draft.product_name,
    draft.color,
    draft.size,
    browseAllOptions,
    optionSearch,
  ]);

  useEffect(() => {
    if (!orderId || !view?.supplier_display_name) {
      setManualOrderRows([]);
      return;
    }
    void loadManualOrderRows(view.supplier_display_name);
  }, [view?.supplier_display_name, orderId, documentId, matchRunId]);

  const visibleRows = useMemo(() => {
    const rows = view?.rows.filter((row) => row.row_candidate_status === "candidate") ?? [];
    return rows.filter((row) => {
      if (filter === "all") return true;
      if (filter === "review") return !row.confirmed && (row.review_required || row.user_status !== "confirmed");
      if (filter === "confirmed") return row.confirmed;
      return row.row_type === filter;
    });
  }, [view, filter]);

  const imageUrl = view && documentId
    ? `${apiBase}/api/pdfs/${documentId}/pages/${pageNumber}/${view.source === "processed" ? "processed" : "rendered"}?dpi=${view.dpi}`
    : "";
  const imageError = Boolean(imageUrl && failedImageUrl === imageUrl);

  async function saveSupplier() {
    if (!documentId) return;
    setBusy("supplier");
    setError("");
    setNotice("");
    try {
      const response = await fetch(`${apiBase}/api/ocr/reviews/${documentId}/supplier`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          supplier_name: supplierInput,
          dpi: 200,
          source: "rendered",
          page_number: pageNumber,
        }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const result = (await response.json()) as ReviewView;
      setView(result);
      setNotice(`거래처 '${result.supplier_display_name}' 확정`);
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "거래처 확정에 실패했습니다.");
    } finally {
      setBusy(null);
    }
  }

  async function loadOptionSuggestions(nextDraft = draft) {
    if (!orderId || !view?.supplier_display_name) {
      setOptionCandidates([]);
      setOptionSuggestMode("");
      return;
    }
    setOptionSuggestBusy(true);
    try {
      const response = await fetch(`${apiBase}/api/orders/option-suggestions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          order_id: orderId,
          supplier: view.supplier_display_name,
          product_name: nextDraft.product_name || null,
          color: nextDraft.color || null,
          size: nextDraft.size || null,
          limit: browseAllOptions ? 120 : 8,
          browse_all: browseAllOptions,
          search: optionSearch.trim() || null,
        }),
      });
      if (!response.ok) {
        setOptionCandidates([]);
        return;
      }
      const payload = (await response.json()) as {
        candidates?: OptionCandidate[];
        mode?: "similar" | "supplier_catalog";
        query?: { product_code?: string | null; product_code_raw?: string | null };
      };
      setOptionCandidates(payload.candidates || []);
      setOptionSuggestMode(payload.mode || "");
      setExtractedProductCode(
        payload.query?.product_code || payload.query?.product_code_raw
          ? {
              raw: payload.query?.product_code_raw || null,
              normalized: payload.query?.product_code || null,
            }
          : null,
      );
    } catch {
      setOptionCandidates([]);
      setOptionSuggestMode("");
      setExtractedProductCode(null);
    } finally {
      setOptionSuggestBusy(false);
    }
  }

  async function persistConfirmedOptionRules(
    fields = draft,
    optionMap = pendingOptionMap,
  ) {
    if (!view?.supplier_display_name || !fields.product_name) return;
    const posts: Promise<Response>[] = [];
    if (optionMap.color) {
      posts.push(
        fetch(`${apiBase}/api/orders/option-rules`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            supplier: view.supplier_display_name,
            product_name: fields.product_name,
            kind: "color",
            janggi_value: optionMap.color.janggi,
            order_value: optionMap.color.order,
            conflict_mode: "replace",
          }),
        }),
      );
    }
    if (optionMap.size) {
      posts.push(
        fetch(`${apiBase}/api/orders/option-rules`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            supplier: view.supplier_display_name,
            product_name: fields.product_name,
            kind: "size",
            janggi_value: optionMap.size.janggi,
            order_value: optionMap.size.order,
            conflict_mode: "replace",
          }),
        }),
      );
    }
    if (posts.length) await Promise.all(posts);
    setPendingOptionMap({});
  }

  async function saveSelectedRow(
    confirm: boolean,
    overrides?: {
      draft?: typeof draft;
      linkedExcelRow?: number | null;
      linkedOptionLabel?: string;
      pendingOptionMap?: typeof pendingOptionMap;
    },
  ) {
    if (!documentId || !selectedRow) return;
    const fields = overrides?.draft ?? draft;
    const excelRow =
      overrides && "linkedExcelRow" in overrides
        ? overrides.linkedExcelRow ?? null
        : linkedExcelRow;
    const optionLabel =
      overrides && "linkedOptionLabel" in overrides
        ? overrides.linkedOptionLabel ?? ""
        : linkedOptionLabel;
    const optionMap = overrides?.pendingOptionMap ?? pendingOptionMap;

    if (confirm && orderId && !optionLabel) {
      setError("발주 옵션을 선택한 뒤 확정하세요. 옵션 미연결 행은 작업 완료로 처리할 수 없습니다.");
      return;
    }
    if (confirm && orderId && excelRow == null) {
      setError("선택한 발주 옵션의 행 번호가 없습니다. 후보를 다시 선택한 뒤 확정하세요.");
      return;
    }
    if (confirm && isKamjangkong && circledReceive == null) {
      setError("깜장콩은 빨간펜 동그라미 여부를 먼저 선택하세요. (있으면 입고 / 없으면 미입고)");
      return;
    }
    setBusy(confirm ? "confirm-row" : "save-row");
    setError("");
    setNotice(confirm ? "매칭 완료 · 확정 및 발주 연결 중…" : "");
    try {
      const response = await fetch(
        `${apiBase}/api/ocr/reviews/${documentId}/rows/${selectedRow.row_id}`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            fields: {
              product_name: fields.product_name,
              color: fields.color,
              size: fields.size,
              quantity: fields.quantity === "" ? null : fields.quantity,
            },
            row_type: fields.row_type,
            confirm,
            dpi: 200,
            source: "rendered",
            page_number: pageNumber,
            order_excel_row: confirm && excelRow != null ? excelRow : null,
            pipeline_id: pipelineId || null,
            circled_receive: isKamjangkong ? circledReceive : null,
          }),
        },
      );
      if (!response.ok) throw new Error(await responseMessage(response));
      const result = (await response.json()) as ReviewView & { pipeline?: PipelineSnapshot };
      setView(result);
      if (!confirm) {
        setNotice("행 수정을 임시 저장했습니다. (학습 규칙은 확정 시에만 저장)");
        return;
      }
      await persistConfirmedOptionRules(fields, optionMap);
      setLinkedOptionLabel("");
      setLinkedExcelRow(null);
      onRowConfirmed?.(selectedRow.row_id, result.pipeline || null);
      const linked = Boolean(result.pipeline?.match_linked);
      const pending = pendingReviewRows(result.rows).filter((row) => row.row_id !== selectedRow.row_id);
      if (pending.length) {
        setSelectedRowId(pending[0].row_id);
        setFilter("review");
        setNotice(
          linked
            ? `매칭 완료 · 확정 및 발주 연결 · 다음 검수 ${pending.length}건`
            : `검수는 저장됐지만 발주 연결 상태를 확인하세요 · 다음 검수 ${pending.length}건`,
        );
      } else {
        setSelectedRowId(null);
        setDoneNotice(true);
        setNotice(
          linked
            ? "매칭 완료 · 확정 및 발주 연결 · 이 문서 검수를 모두 처리했습니다."
            : "이 문서의 검수 항목을 모두 처리했습니다.",
        );
        onDocumentReviewComplete?.();
      }
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "행 저장에 실패했습니다.");
    } finally {
      setBusy(null);
    }
  }

  async function loadManualOrderRows(supplierName: string) {
    if (!orderId) return;
    setManualBusy(true);
    try {
      const params = new URLSearchParams({ supplier: supplierName });
      if (matchRunId) params.set("match_run_id", matchRunId);
      const response = await fetch(
        `${apiBase}/api/orders/${orderId}/supplier-rows?${params.toString()}`,
      );
      if (!response.ok) throw new Error(await responseMessage(response));
      const payload = (await response.json()) as {
        rows?: ManualOrderRow[];
        by_document?: Record<string, { entries?: Array<Record<string, unknown>> }>;
      };
      const saved =
        (documentId && payload.by_document?.[documentId]?.entries) || [];
      const savedMap = new Map(
        saved.map((entry) => [Number(entry.excel_row), entry] as const),
      );
      setManualOrderRows(
        (payload.rows || []).map((row) => {
          const prior = savedMap.get(Number(row.excel_row));
          return {
            ...row,
            input_received:
              prior?.received_qty != null ? String(prior.received_qty) : "",
            input_missing:
              prior?.missing_qty != null ? String(prior.missing_qty) : "",
          };
        }),
      );
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "발주 행을 불러오지 못했습니다.");
      setManualOrderRows([]);
    } finally {
      setManualBusy(false);
    }
  }

  function renderManualOrderTable(rows: ManualOrderRow[]) {
    return (
      <div className="manual-order-qty-table" style={{ overflowX: "auto" }}>
        <table className="wb-table">
          <thead>
            <tr>
              <th>상품명</th>
              <th>옵션</th>
              <th>발주</th>
              <th>기존미송</th>
              <th>입고수량</th>
              <th>미송수량</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.excel_row}>
                <td>{row.product_name || "—"}</td>
                <td>{row.option || "—"}</td>
                <td>{row.order_qty ?? "—"}</td>
                <td>{row.missing_qty ?? "—"}</td>
                <td>
                  <input
                    type="number"
                    value={row.input_received ?? ""}
                    style={{ width: "4.5rem" }}
                    onChange={(event) => {
                      const value = event.target.value;
                      setManualOrderRows((prev) =>
                        prev.map((item) =>
                          item.excel_row === row.excel_row
                            ? { ...item, input_received: value }
                            : item,
                        ),
                      );
                    }}
                  />
                </td>
                <td>
                  <input
                    type="number"
                    value={row.input_missing ?? ""}
                    style={{ width: "4.5rem" }}
                    onChange={(event) => {
                      const value = event.target.value;
                      setManualOrderRows((prev) =>
                        prev.map((item) =>
                          item.excel_row === row.excel_row
                            ? { ...item, input_missing: value }
                            : item,
                        ),
                      );
                    }}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  async function saveManualOrderQty() {
    if (!orderId || !documentId || !view?.supplier_display_name) return;
    const entries = manualOrderRows
      .map((row) => ({
        excel_row: row.excel_row,
        received_qty: row.input_received === "" ? null : Number(row.input_received),
        missing_qty: row.input_missing === "" ? null : Number(row.input_missing),
        barcode: row.barcode,
        product_name: row.product_name,
        option: row.option,
      }))
      .filter(
        (entry) =>
          entry.received_qty != null ||
          entry.missing_qty != null,
      );
    if (!entries.length) {
      setError("입고수량 또는 미송수량을 하나 이상 입력하세요.");
      return;
    }
    setBusy("manual-qty");
    setError("");
    try {
      const response = await fetch(`${apiBase}/api/receiving/manual-order-qty`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          order_id: orderId,
          document_id: documentId,
          supplier: view.supplier_display_name,
          pipeline_id: pipelineId || null,
          entries,
        }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const result = (await response.json()) as {
        pipeline?: PipelineSnapshot | null;
        document_done?: boolean;
      };
      setNotice(
        result.document_done
          ? "발주 수량 입력 완료 · 입고/완료 엑셀에 반영됩니다."
          : "발주 수량을 저장했습니다.",
      );
      if (result.pipeline) {
        onRowConfirmed?.("manual-order-qty", result.pipeline);
      }
      onDocumentReviewComplete?.();
      setDoneNotice(true);
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "수량 저장에 실패했습니다.");
    } finally {
      setBusy(null);
    }
  }

  async function applyOptionCandidate(candidate: OptionCandidate) {
    if (busy !== null) return;
    if (isKamjangkong && circledReceive == null) {
      setError("깜장콩은 빨간펜 동그라미 여부를 먼저 선택하세요. (있으면 입고 / 없으면 미입고)");
      return;
    }
    const excelRow =
      typeof candidate.excel_row === "number" ? candidate.excel_row : null;
    if (excelRow == null) {
      setError("선택한 발주 옵션의 행 번호가 없습니다. 다른 후보를 선택하세요.");
      return;
    }
    const nextDraft = {
      ...draft,
      product_name: candidate.product_name || draft.product_name,
      color: candidate.order_color || draft.color,
      size: candidate.order_size || draft.size,
    };
    const nextMap: typeof pendingOptionMap = {};
    const sourceColor = janggiOption.color || draft.color;
    const sourceSize = janggiOption.size || draft.size;
    if (sourceColor && candidate.order_color && sourceColor !== candidate.order_color) {
      nextMap.color = { janggi: sourceColor, order: candidate.order_color };
    }
    if (sourceSize && candidate.order_size && sourceSize !== candidate.order_size) {
      nextMap.size = { janggi: sourceSize, order: candidate.order_size };
    }
    const label = `${candidate.product_name || ""} · ${candidate.option || `${candidate.order_color}/${candidate.order_size}`}`;
    setDraft(nextDraft);
    setPendingOptionMap(nextMap);
    setLinkedOptionLabel(label.trim());
    setLinkedExcelRow(excelRow);
    setNotice(`매칭 완료: ${label}`);
    await saveSelectedRow(true, {
      draft: nextDraft,
      linkedExcelRow: excelRow,
      linkedOptionLabel: label.trim(),
      pendingOptionMap: nextMap,
    });
  }

  async function confirmEligibleRows() {
    if (!documentId) return;
    setBusy("confirm-all");
    setError("");
    setNotice("");
    try {
      const response = await fetch(`${apiBase}/api/ocr/reviews/${documentId}/confirm-rows`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ dpi: 200, source: "rendered", page_number: pageNumber }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const result = (await response.json()) as ReviewView & {
        batch_confirm_summary?: { confirmed: number; skipped: number };
      };
      setView(result);
      setNotice(
        `일괄 확정 ${result.batch_confirm_summary?.confirmed ?? 0}건, 건너뜀 ${result.batch_confirm_summary?.skipped ?? 0}건`,
      );
    } catch (confirmError) {
      setError(confirmError instanceof Error ? confirmError.message : "일괄 확정에 실패했습니다.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="ocr-review-panel" aria-label="OCR 상품 검수">
      <header className="ocr-review-header">
        <div>
          <p className="eyebrow">STEPS 4–5</p>
          <h3>OCR 검수 · 거래처 확정</h3>
          <p className="ocr-review-subtitle">
            {view?.filename ?? filename ?? "PDF를 선택하세요"}
            {view ? ` · 확정 ${view.confirmed_row_count} / 미완료 ${view.pending_row_count}` : ""}
          </p>
        </div>
        <span className="analysis-state" role="status">
          {loading ? "검수 데이터 로딩" : view ? "검수 가능" : documentId ? "OCR 필요" : "문서 미선택"}
        </span>
      </header>

      {view ? (
        <div className="supplier-review-bar">
          <label>
            거래처명
            <input
              value={supplierInput}
              onChange={(event) => setSupplierInput(event.target.value)}
              placeholder="거래처명을 입력 후 확정"
            />
          </label>
          <button
            className="primary-button"
            disabled={busy !== null || !supplierInput.trim()}
            onClick={() => void saveSupplier()}
            type="button"
          >
            {busy === "supplier" ? "저장 중..." : view.supplier_status === "confirmed" ? "거래처 다시 확정" : "거래처 확정"}
          </button>
          <small className={view.supplier_status === "confirmed" ? "is-confirmed" : "is-pending"}>
            {view.supplier_status === "confirmed" ? "확정됨" : "미확정"}
          </small>
        </div>
      ) : null}

      {view ? (
        <div className="analysis-stats" aria-label="검수 현황">
          <div><small>상품 행</small><strong>{view.product_row_candidate_count}</strong></div>
          <div><small>판매</small><strong>{view.sale_row_count}</strong></div>
          <div><small>반품</small><strong>{view.return_row_count}</strong></div>
          <div><small>교환</small><strong>{view.exchange_row_count}</strong></div>
          <div className="needs-review"><small>미완료</small><strong>{view.pending_row_count}</strong></div>
          <div><small>확정</small><strong>{view.confirmed_row_count}</strong></div>
        </div>
      ) : null}

      {error ? <p className="analysis-error" role="alert">{error}</p> : null}
      {notice ? <p className="analysis-notice">{notice}</p> : null}

      {!documentId ? (
        <div className="analysis-placeholder">왼쪽에서 PDF를 선택하세요.</div>
      ) : loading ? (
        <div className="analysis-placeholder" role="status">검수 화면을 준비하는 중…</div>
      ) : view ? (
        <div className="analysis-content">
          <section className="analysis-source-panel" aria-label="원본 미리보기">
            <div className="analysis-section-heading">
              <div>
                <h4>원본 페이지</h4>
                <small>수정값은 review sidecar에만 저장됩니다</small>
              </div>
              <div className="analysis-zoom-controls" role="group" aria-label="원본 확대·축소">
                <button
                  type="button"
                  className="analysis-zoom-btn"
                  disabled={zoomPercent <= 25}
                  onClick={() => adjustZoom(-10)}
                  aria-label="축소"
                >
                  −
                </button>
                <span className="analysis-zoom-label">{zoomPercent}%</span>
                <button
                  type="button"
                  className="analysis-zoom-btn"
                  disabled={zoomPercent >= 300}
                  onClick={() => adjustZoom(10)}
                  aria-label="확대"
                >
                  +
                </button>
                <button
                  type="button"
                  className="analysis-zoom-reset"
                  onClick={() => setZoomPercent(DEFAULT_ZOOM)}
                >
                  기본
                </button>
              </div>
            </div>
            <div className="analysis-image-viewport">
              {view.image_width && view.image_height && !imageError ? (
                <div className="analysis-image-scaler" style={{ width: `${zoomPercent}%` }}>
                  <Image
                    alt={`${view.filename ?? filename ?? "PDF"} ${pageNumber}페이지`}
                    height={view.image_height}
                    onError={() => setFailedImageUrl(imageUrl)}
                    src={imageUrl}
                    unoptimized
                    width={view.image_width}
                  />
                </div>
              ) : (
                <div className="analysis-placeholder">
                  <strong>{imageError ? "이미지를 불러오지 못했습니다." : "이미지 정보가 없습니다."}</strong>
                </div>
              )}
            </div>
          </section>

          <section className="analysis-results-panel" aria-label="상품 행 검수">
            <div className="analysis-section-heading results-heading">
              <div>
                <h4>상품 행</h4>
                <small>검수 필요 행만 우선 표시</small>
              </div>
              <div className="analysis-filters" role="group" aria-label="필터">
                {([
                  ["review", "미완료"],
                  ["confirmed", "확정"],
                  ["sale", "판매"],
                  ["return", "반품"],
                  ["exchange", "교환"],
                  ["all", "전체"],
                ] as [Filter, string][]).map(([value, label]) => (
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

            <div className="review-actions-row">
              <button
                className="upload-button"
                disabled={busy !== null || view.supplier_status !== "confirmed"}
                onClick={() => void confirmEligibleRows()}
                type="button"
              >
                {busy === "confirm-all" ? "일괄 확정 중..." : "가능 행 일괄 확정"}
              </button>
            </div>

            <div className="analysis-row-list">
              {visibleRows.length ? visibleRows.map((row) => (
                <button
                  aria-pressed={selectedRowId === row.row_id}
                  className={`analysis-row-card ${selectedRowId === row.row_id ? "is-selected" : ""}`}
                  key={row.row_id}
                  onClick={() => setSelectedRowId(row.row_id)}
                  type="button"
                >
                  <span className={`row-kind kind-${row.row_type}`}>{rowTypeLabel(row.row_type)}</span>
                  <span className={`row-kind kind-${row.decision}`}>{decisionLabel(row.decision)}</span>
                  <span className={`row-kind kind-${row.user_status}`}>{row.confirmed ? "확정" : row.edited ? "수정됨" : "미확인"}</span>
                  <span className="analysis-row-text">{row.combined_text || "인식 텍스트 없음"}</span>
                  <span className="analysis-row-fields">
                    {FIELD_NAMES.map((fieldName) => (
                      <span className={`field-chip field-${row.fields?.[fieldName]?.status ?? "missing"}`} key={fieldName}>
                        {FIELD_LABELS[fieldName]}: {row.fields?.[fieldName]?.value ?? "—"}
                      </span>
                    ))}
                  </span>
                </button>
              )) : showManualOrderQty ? (
                <div className="analysis-placeholder compact">
                  OCR 상품 행 없음 · 오른쪽에서 발주 수량을 직접 입력하세요.
                </div>
              ) : (
                <div className="analysis-placeholder compact">표시할 상품 행이 없습니다.</div>
              )}
            </div>

            <div className="analysis-detail">
              {showManualOrderQty ? (
                <>
                  <div className="analysis-detail-heading">
                    <div>
                      <small>OCR 불가 · 발주 수량 직접 입력</small>
                      <h4>{view?.supplier_display_name || filename || "거래처"}</h4>
                    </div>
                  </div>
                  <p className="wb-hint">
                    손글씨 등으로 상품 행을 못 읽었습니다. 발주 엑셀 기준으로 입고·미송 숫자만 넣으면
                    입고 CSV / 완료 엑셀에 반영됩니다.
                  </p>
                  {manualBusy ? (
                    <p className="wb-hint">발주 행을 불러오는 중…</p>
                  ) : !manualOrderRows.length ? (
                    <p className="wb-hint">이 거래처 발주 행이 없습니다. 거래처명·발주 엑셀을 확인하세요.</p>
                  ) : (
                    renderManualOrderTable(manualOrderRows)
                  )}
                  <div className="review-actions-row">
                    <button
                      className="upload-button"
                      type="button"
                      disabled={busy !== null || manualBusy || !manualOrderRows.length}
                      onClick={() => void saveManualOrderQty()}
                    >
                      {busy === "manual-qty" ? "저장 중…" : "입력한 수량 확정"}
                    </button>
                  </div>
                  {doneNotice ? (
                    <div className="analysis-notice">수량 입력을 저장했습니다. 작업대로 돌아가면 예외가 갱신됩니다.</div>
                  ) : null}
                </>
              ) : selectedRow && selectedRow.row_candidate_status === "candidate" ? (
                <>
                  <div className="analysis-detail-heading">
                    <div>
                      <small>선택한 행 수정</small>
                      <h4>{selectedRow.combined_text || "인식 텍스트 없음"}</h4>
                    </div>
                  </div>
                  {isKamjangkong ? (
                    <div className="wb-card" style={{ marginBottom: "0.75rem", padding: "0.75rem" }}>
                      <strong>깜장콩 · 빨간펜 동그라미</strong>
                      <p className="wb-hint">
                        상단 「빨간펜」기준으로, 수량에 빨간 동그라미가 있는 옵션만 입고입니다. 없으면 미입고(미송)입니다.
                      </p>
                      <div className="analysis-zoom-controls" style={{ gap: "0.5rem" }}>
                        <button
                          type="button"
                          className={`analysis-zoom-btn ${circledReceive === true ? "is-active" : ""}`}
                          onClick={() => setCircledReceive(true)}
                        >
                          동그라미 있음 · 입고
                        </button>
                        <button
                          type="button"
                          className={`analysis-zoom-btn ${circledReceive === false ? "is-active" : ""}`}
                          onClick={() => setCircledReceive(false)}
                        >
                          동그라미 없음 · 미입고
                        </button>
                      </div>
                    </div>
                  ) : null}
                  <div className="wb-hint" style={{ marginBottom: "0.75rem" }}>
                    <div>원본 OCR: {(selectedRow.raw_texts || []).filter(Boolean).join(" · ") || "—"}</div>
                    {selectedRow.option_split ? (
                      <div className="option-split-panel">
                        <div>
                          자동 분리 · 상품명 {selectedRow.option_split.product_name || "—"}
                          {" · "}색상 {selectedRow.option_split.color || "—"}
                          {" · "}사이즈 {selectedRow.option_split.size || "—"}
                        </div>
                        <div>
                          신뢰도 {selectedRow.option_split.confidence || "—"}
                          {selectedRow.option_split.method
                            ? ` · 방식 ${selectedRow.option_split.method}`
                            : ""}
                          {selectedRow.option_split.repaired ? " · 구분자 복원" : ""}
                        </div>
                        {(selectedRow.option_split.candidates || []).length ? (
                          <div>
                            발주 후보{" "}
                            {(selectedRow.option_split.candidates || [])
                              .slice(0, 5)
                              .map((item) => {
                                const name = String(item.product_name || "");
                                const option = String(item.option || "");
                                return [name, option].filter(Boolean).join(" / ");
                              })
                              .filter(Boolean)
                              .join(" · ") || "—"}
                          </div>
                        ) : null}
                      </div>
                    ) : null}
                    {selectedRow.linked_band_row_ids?.length ? (
                      <div>
                        인접 밴드 연결 {selectedRow.linked_band_row_ids.length}건
                        {selectedRow.extraction_confidence
                          ? ` · 신뢰도 ${selectedRow.extraction_confidence}`
                          : ""}
                        {(selectedRow.band_link_evidence || []).map((item, index) => (
                          <div key={`${item.absorbed_row_id || index}`}>
                            ← {(item.absorbed_text || "").slice(0, 80) || item.absorbed_row_id}
                          </div>
                        ))}
                      </div>
                    ) : null}
                  </div>
                  <div className="review-edit-grid">
                    {FIELD_NAMES.map((fieldName) => (
                      <label key={fieldName}>
                        {FIELD_LABELS[fieldName]}
                        <input
                          value={draft[fieldName]}
                          onChange={(event) =>
                            setDraft((current) => ({ ...current, [fieldName]: event.target.value }))
                          }
                        />
                      </label>
                    ))}
                    <label>
                      판매/반품/교환
                      <select
                        value={draft.row_type}
                        onChange={(event) =>
                          setDraft((current) => ({
                            ...current,
                            row_type: event.target.value as RowType,
                          }))
                        }
                      >
                        <option value="sale">판매</option>
                        <option value="return">반품</option>
                        <option value="exchange">교환</option>
                        <option value="unknown">미확정</option>
                      </select>
                    </label>
                  </div>
                  {orderId ? (
                    <div className="option-suggest-box">
                      <strong>
                        발주 옵션 {optionSuggestMode === "supplier_catalog" ? "전체 후보" : "추천"}
                      </strong>
                      {extractedProductCode?.normalized ? (
                        <p className="wb-hint">
                          추출 상품코드: {extractedProductCode.raw || extractedProductCode.normalized}
                          {extractedProductCode.raw &&
                          extractedProductCode.normalized &&
                          extractedProductCode.raw.replace(/[^A-Za-z0-9]/gi, "").toUpperCase() !==
                            extractedProductCode.normalized
                            ? ` → ${extractedProductCode.normalized}`
                            : ""}
                        </p>
                      ) : null}
                      {linkedOptionLabel ? (
                        <p className="wb-hint is-confirmed">
                          {busy === "confirm-row" ? "매칭 완료 · 저장 중…" : `매칭 완료: ${linkedOptionLabel}`}
                        </p>
                      ) : (
                        <p className="wb-hint">후보를 선택하면 바로 확정·저장됩니다. 수정이 필요하면 위 필드를 고치세요.</p>
                      )}
                      <div className="option-suggest-toolbar">
                        <input
                          value={optionSearch}
                          placeholder="상품명·색상·사이즈 검색"
                          onChange={(event) => {
                            setOptionSearch(event.target.value);
                            setBrowseAllOptions(true);
                          }}
                        />
                        <button
                          type="button"
                          className="wb-btn wb-btn-sm"
                          disabled={optionSuggestBusy}
                          onClick={() => {
                            setOptionSearch("");
                            setBrowseAllOptions(true);
                          }}
                        >
                          거래처 전체 후보
                        </button>
                      </div>
                      {optionSuggestBusy ? (
                        <p className="wb-hint">후보를 검색하는 중…</p>
                      ) : !optionCandidates.length ? (
                        <p className="wb-hint">
                          유사 추천이 없습니다. 「거래처 전체 후보」또는 검색으로 직접 선택하세요.
                        </p>
                      ) : (
                        <ul className="option-suggest-list">
                          {optionCandidates.map((candidate) => (
                            <li key={`${candidate.excel_row}-${candidate.option}`}>
                              <div>
                                <strong>
                                  {candidate.product_name} ·{" "}
                                  {candidate.option ||
                                    `${candidate.order_color}/${candidate.order_size}`}
                                </strong>
                                <p>
                                  유사도 {Math.round((candidate.score || 0) * 100)}%
                                  {candidate.product_code_match
                                    ? ` · 코드일치${candidate.matched_product_code ? `(${candidate.matched_product_code})` : ""}`
                                    : ""}
                                  {candidate.order_qty != null ? ` · 발주 ${candidate.order_qty}` : ""}
                                  {candidate.remembered_rule ? " · 저장 규칙" : ""}
                                  {" · "}
                                  {(candidate.reasons || []).slice(0, 3).join(" · ")}
                                </p>
                              </div>
                              <button
                                type="button"
                                className="wb-btn wb-btn-sm wb-btn-primary"
                                disabled={busy !== null}
                                onClick={() => void applyOptionCandidate(candidate)}
                              >
                                {busy === "confirm-row" ? "저장 중…" : "선택 · 확정"}
                              </button>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  ) : (
                    <p className="wb-hint">발주 엑셀이 연결된 경우 옵션 추천이 표시됩니다.</p>
                  )}
                  <div className="review-actions-row">
                    <button
                      className="upload-button"
                      disabled={busy !== null}
                      onClick={() => void saveSelectedRow(false)}
                      type="button"
                    >
                      {busy === "save-row" ? "저장 중..." : "수정만 임시 저장"}
                    </button>
                    <button
                      className="upload-button"
                      disabled={busy !== null || (Boolean(orderId) && linkedExcelRow == null)}
                      onClick={() => void saveSelectedRow(true)}
                      type="button"
                    >
                      {busy === "confirm-row" ? "저장 중..." : "확정 및 저장"}
                    </button>
                    <small className="wb-hint">
                      옵션 선택은 자동 확정됩니다. 필드만 고쳤을 때 임시 저장/확정을 쓰세요.
                    </small>
                  </div>
                  {selectedRow.review_reasons.length ? (
                    <div className="review-reasons">
                      <strong>검수 사유</strong>
                      <ul>{selectedRow.review_reasons.slice(0, 8).map((reason) => <li key={reason}>{reason}</li>)}</ul>
                    </div>
                  ) : null}
                  {doneNotice ? (
                    <div className="analysis-notice">이 문서 검수가 완료되었습니다. 다음 예외로 이동합니다.</div>
                  ) : null}
                  {showAbsentOrderManual ? (
                    <div className="wb-card" style={{ marginTop: "1rem", padding: "0.75rem" }}>
                      <strong>전표에 없는 발주 옵션 · 수동 입고</strong>
                      <p className="wb-hint">
                        OCR/장끼에 안 잡힌 발주 행입니다. 입고됐으면 수량을 입력해 확정하세요.
                      </p>
                      {manualBusy ? (
                        <p className="wb-hint">발주 행을 불러오는 중…</p>
                      ) : (
                        renderManualOrderTable(absentManualRows)
                      )}
                      <div className="review-actions-row">
                        <button
                          className="upload-button"
                          type="button"
                          disabled={busy !== null || manualBusy || !absentManualRows.length}
                          onClick={() => void saveManualOrderQty()}
                        >
                          {busy === "manual-qty" ? "저장 중…" : "전표 없는 옵션 수량 확정"}
                        </button>
                      </div>
                    </div>
                  ) : null}
                </>
              ) : showAbsentOrderManual ? (
                <div className="wb-card" style={{ padding: "0.75rem" }}>
                  <strong>전표에 없는 발주 옵션 · 수동 입고</strong>
                  <p className="wb-hint">
                    OCR/장끼에 안 잡힌 발주 행입니다. 입고됐으면 수량을 입력해 확정하세요.
                  </p>
                  {manualBusy ? (
                    <p className="wb-hint">발주 행을 불러오는 중…</p>
                  ) : (
                    renderManualOrderTable(absentManualRows)
                  )}
                  <div className="review-actions-row">
                    <button
                      className="upload-button"
                      type="button"
                      disabled={busy !== null || manualBusy || !absentManualRows.length}
                      onClick={() => void saveManualOrderQty()}
                    >
                      {busy === "manual-qty" ? "저장 중…" : "전표 없는 옵션 수량 확정"}
                    </button>
                  </div>
                  {doneNotice ? (
                    <div className="analysis-notice">수량 입력을 저장했습니다. 작업대로 돌아가면 예외가 갱신됩니다.</div>
                  ) : null}
                </div>
              ) : (
                <div className="analysis-placeholder compact">수정할 상품 행을 선택하세요.</div>
              )}
            </div>
          </section>
        </div>
      ) : (
        <div className="analysis-placeholder">이 문서의 성공한 OCR 결과가 없습니다. 먼저 전체 OCR을 실행하세요.</div>
      )}
    </section>
  );
}
