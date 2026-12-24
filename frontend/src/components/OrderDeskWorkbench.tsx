"use client";

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
} from "react";
import {
  DataSheetGrid,
  keyColumn,
  intColumn,
  createTextColumn,
} from "react-datasheet-grid";
import "react-datasheet-grid/dist/style.css";
import { API_BASE, exportDateStamp, exportDownloadUrl, responseMessage } from "../lib/api";

type DeskColumn = { key: string; label: string; editable: boolean };

type CandidateScore = {
  excel_row?: number;
  product_name?: string;
  option?: string;
  order_qty?: number | null;
  missing_qty?: number | null;
  tag?: string;
  rank_score?: number;
  name_score?: number;
  color_score?: number;
  color_reason?: string;
  size_score?: number;
  size_reason?: string;
  qty_bonus?: number;
  qty_reason?: string | null;
};

type OcrLink = {
  match_id?: string;
  status?: string;
  document_id?: string;
  row_id?: string;
  filename?: string;
  product_name?: string;
  color?: string;
  size?: string;
  quantity?: number | null;
  combined_text?: string;
  confidence_tier?: string;
  match_reasons?: string[];
  option_score_detail?: CandidateScore;
  candidate_scores?: CandidateScore[];
  suggested_order_row?: {
    excel_row?: number;
    product_name?: string;
    option?: string;
  } | null;
  /** Image-space bbox [x0,y0,x1,y1] for janggi overlay. */
  bbox?: number[] | null;
  image_width?: number;
  image_height?: number;
};

type DeskRow = Record<string, unknown> & {
  row_id: string;
  excel_row?: number;
  origin?: string;
  row_status?: string;
  desk_status?: string;
  ocr_link_count?: number;
  ocr_links?: OcrLink[];
  receive_gate_blocked?: boolean;
  receive_gate?: {
    ok?: boolean;
    ceiling?: number;
    money_implied_qty?: number | null;
    reasons?: string[];
  } | null;
};

type SupplierDeskStatus = {
  name: string;
  status: "ok" | "review" | "missing_pdf";
  label: string;
  review_count: number;
  unregistered_count: number;
  has_pdf?: boolean;
  has_ocr?: boolean;
  total: number;
};

type UnregisteredOcr = {
  match_id?: string;
  status?: string;
  supplier?: string;
  product_name?: string;
  product_code?: string;
  color?: string;
  size?: string;
  quantity?: number | null;
  document_id?: string;
  row_id?: string;
  filename?: string;
  page_number?: number;
  combined_text?: string;
  link_status?: string;
};

type DefectExchangeRow = {
  row_id?: string;
  excel_row?: number;
  supplier?: string;
  product_name?: string;
  option?: string;
  received_qty?: number;
  defect_qty?: number;
  exchange_qty?: number;
  label?: string;
};

type Worksheet = {
  order_id: string;
  filename?: string;
  revision: number;
  updated_at?: string | null;
  columns: DeskColumn[];
  rows: DeskRow[];
  suppliers: string[];
  supplier_statuses?: SupplierDeskStatus[];
  unregistered_ocr_products?: UnregisteredOcr[];
  defect_exchange_rows?: DefectExchangeRow[];
  misong_confirm_suppliers?: string[];
  can_undo?: boolean;
  stats?: Record<string, number>;
};

type SimilarityPair = {
  excel_row: number | null;
  option: string;
  product_name: string;
  score: number;
  color: string;
};

type PdfDoc = { id: string; filename: string; page_count: number };

type OptionCandidate = {
  excel_row?: number;
  product_name?: string;
  option?: string;
  barcode?: string;
  score?: number;
  supplier?: string;
};

type SupplierStat = {
  name: string;
  total: number;
  review: number;
  unregistered: number;
  tone: "ok" | "review" | "missing";
  label: string;
};

export type DeskLiveStats = {
  reviewNeeded: number;
  unlinked: number;
  linked: number;
  /** 불량교환 strip (입고 > 발주+미송). */
  defectExchange: number;
  /** 교환 처리 strip / KPI (desk_status === 교환). */
  exchangeProcess: number;
  /** 입고 계산 완료 필터와 같은 작업대 행 수 (desk_status === 정상 입고). */
  receivedDone: number;
  /** 미송 처리 필터와 같은 작업대 행 수 (desk_status === 미송). */
  misongDone: number;
};

export type DeskKpiFilter =
  | "linked"
  | "unlinked"
  | "review"
  | "received"
  | "misong"
  | "exchange";

export const DESK_KPI_FILTER_LABEL: Record<DeskKpiFilter, string> = {
  linked: "발주 옵션 연결",
  unlinked: "발주 옵션 미연결",
  review: "검수 필요",
  received: "입고 계산 완료",
  misong: "미송 처리",
  exchange: "교환 처리",
};

type Props = {
  apiBase?: string;
  orderId: string | null;
  orderFilename?: string | null;
  documents: PdfDoc[];
  matchRunId?: string | null;
  pipelineId?: string | null;
  pipelineDocumentIds?: string[] | null;
  exportId?: string | null;
  onExportReady?: (exportId: string) => void;
  /** Live 검수/미연결 counts for main KPI (decreases as desk marks 검수완료). */
  onDeskStats?: (stats: DeskLiveStats) => void;
  /** Hide top toolbar (검색/상태/내보내기 링크 등) when embedded on main workbench. */
  embedded?: boolean;
  /** 상단 KPI 카드가 고른 작업대 행 필터. */
  kpiFilter?: DeskKpiFilter | null;
  onKpiFilterClear?: () => void;
};

const QTY_KEYS = new Set(["order_qty", "missing_qty", "exchange_qty", "received_qty", "ocr_link_count"]);

type CellPatch = { order_id: string; row_id: string; field: string; value: unknown };

/** 서버가 값 자체를 거부한 경우(바코드 중복 등). 다시 보내도 성공하지 않는다. */
class PatchRejectedError extends Error {}

/** 서버 데이터 위에 아직 저장되지 않은 입력을 다시 얹는다. */
function overlayUnsaved(data: Worksheet, unsaved: CellPatch[]): Worksheet {
  if (!unsaved.length) return data;
  const byRow = new Map<string, Record<string, unknown>>();
  for (const patch of unsaved) {
    byRow.set(patch.row_id, { ...byRow.get(patch.row_id), [patch.field]: patch.value });
  }
  return {
    ...data,
    rows: data.rows.map((row) => {
      const values = byRow.get(String(row.row_id));
      if (!values) return row;
      const status = String(row.desk_status || "");
      return {
        ...row,
        ...values,
        desk_status: ["", "검수 필요", "발주", "발주 옵션 연결"].includes(status)
          ? "검수 완료"
          : status,
        desk_reviewed: true,
      };
    }),
  };
}
const CORE_COLUMN_KEYS = new Set([
  "barcode",
  "supplier",
  "product_name",
  "option",
  "order_qty",
  "missing_qty",
  "exchange_qty",
  "received_qty",
  "desk_status",
  "ocr_link_count",
]);

/** Drop multi-page scan tails: 깜장콩1 / 깜장콩2 → 깜장콩 */
function stripScanPartSuffix(stem: string): string {
  const stripped = stem.replace(/\d{1,2}$/u, "");
  return stripped.length >= 2 ? stripped : stem;
}

function normalizeLabel(value: string): string {
  const stem = value
    .replace(/\.pdf$/i, "")
    .replace(/^[^_]*__/u, "") // strip uuid__ prefix from stored filenames
    .replace(/[\s_\-·,，/／|()]/g, "")
    .toLowerCase();
  return stripScanPartSuffix(stem);
}

/** 키키샵 → 키키 (장끼 짧은 상호 ↔ 발주 상호). */
function supplierCoreLabel(value: string): string {
  let text = normalizeLabel(value);
  const suffixes = ["shop", "store", "mall", "샵", "스토어", "몰", "도매", "의류"];
  let changed = true;
  while (changed && text.length > 2) {
    changed = false;
    for (const suffix of suffixes) {
      if (text.endsWith(suffix) && text.length - suffix.length >= 2) {
        text = text.slice(0, -suffix.length);
        changed = true;
        break;
      }
    }
  }
  return text;
}

function suppliersMatchLabel(left: string, right: string): boolean {
  const a = normalizeLabel(left);
  const b = normalizeLabel(right);
  if (!a || !b) return false;
  if (a === b) return true;
  const ac = supplierCoreLabel(a);
  const bc = supplierCoreLabel(b);
  if (ac && bc && ac === bc) return true;
  const containmentOk = (short: string, long: string) => {
    if (short.length < 2 || long.length <= short.length) return false;
    if (!(long.startsWith(short) || long.endsWith(short))) return false;
    if (short.length < 3 && short.length / long.length < 0.5) return false;
    return true;
  };
  for (const [x, y] of [
    [a, b],
    [ac, bc],
    [ac, b],
    [a, bc],
  ] as const) {
    if (!x || !y) continue;
    const [short, long] = x.length <= y.length ? [x, y] : [y, x];
    if (containmentOk(short, long)) return true;
  }
  return false;
}

function splitSupplierParts(value: string): string[] {
  return value
    .replace(/\.pdf$/i, "")
    .replace(/^[^_]*__/u, "")
    .split(/[,，/／|·∙・、]+/u)
    .map((part) => part.trim())
    .filter(Boolean);
}

function pdfMatchesSupplier(doc: PdfDoc, supplier: string): boolean {
  const needle = normalizeLabel(supplier);
  if (!needle || needle.length < 2) return false;
  const stem = normalizeLabel(doc.filename);
  if (suppliersMatchLabel(stem, needle)) return true;
  if (splitSupplierParts(doc.filename).some((part) => suppliersMatchLabel(part, supplier))) {
    return true;
  }
  return false;
}

function selectedIncludesSupplier(selected: string[], supplier: string): boolean {
  if (!selected.length) return true;
  return selected.some((name) => suppliersMatchLabel(name, supplier));
}

const SUPPLIER_TONE_RANK = { review: 0, ok: 1, missing: 2 } as const;

function supplierToneForSort(
  item: SupplierStat,
  hold: Record<string, SupplierStat["tone"]> | null,
): SupplierStat["tone"] {
  return hold?.[item.name] ?? item.tone;
}

function sortSupplierStats(
  items: SupplierStat[],
  hold: Record<string, SupplierStat["tone"]> | null,
): SupplierStat[] {
  return [...items].sort((a, b) => {
    const ra = SUPPLIER_TONE_RANK[supplierToneForSort(a, hold)] ?? 9;
    const rb = SUPPLIER_TONE_RANK[supplierToneForSort(b, hold)] ?? 9;
    if (ra !== rb) return ra - rb;
    return a.name.localeCompare(b.name, "ko");
  });
}

function findPdfForSupplier(docs: PdfDoc[], supplier: string): PdfDoc | undefined {
  return docs.find((d) => pdfMatchesSupplier(d, supplier));
}

function findPdfsForSupplier(docs: PdfDoc[], supplier: string): PdfDoc[] {
  return docs.filter((d) => pdfMatchesSupplier(d, supplier));
}

const SIM_COLORS = [
  "#db2777",
  "#2563eb",
  "#059669",
  "#d97706",
  "#7c3aed",
  "#0891b2",
  "#ea580c",
  "#4f46e5",
];

function rowTone(status: string | undefined): "ok" | "review" | "block" | "wait" | "exchange" {
  const s = String(status || "");
  if (s === "교환") return "exchange";
  if (s === "정상 입고" || s === "검수 완료") return "ok";
  if (s === "검수 필요") return "review";
  if (s === "취소" || s === "대체됨") return "block";
  return "wait";
}

function toneLabel(tone: "ok" | "review" | "block" | "wait" | "exchange"): string {
  if (tone === "ok") return "정상 완료";
  if (tone === "review") return "검수 필요";
  if (tone === "block") return "작업 차단";
  if (tone === "exchange") return "교환 처리";
  return "일반 대기";
}

const DESK_DONE = new Set(["정상 입고", "검수 완료", "미송", "교환"]);

/** Suppliers with janggi PDF/OCR — set from the live workbench for 미송분 대조. */
let janggiSupplierSet = new Set<string>();

function setJanggiSupplierSet(names: Iterable<string>) {
  janggiSupplierSet = new Set(
    Array.from(names, (n) => String(n || "").trim()).filter(Boolean),
  );
}

/** Columns to paint yellow so operators see exactly what still needs review.
 *
 * 검수 필요 = 장끼 있음 + 발주≥1 + 입고 비어 있음.
 * 발주0·미송만 있는 행은 당일 입고 대상이 아니므로 노랑 제외.
 * ReceiveGate 실패(수량 상한/단가×수량 불일치)도 입고·상태를 노랑으로 표시.
 */
function reviewHighlightKeys(row: DeskRow): Set<string> {
  const keys = new Set<string>();
  if (row.row_status && row.row_status !== "active") return keys;
  const status = String(row.desk_status || "");
  if (DESK_DONE.has(status)) return keys;
  const orderQty = Number(row.order_qty || 0);
  const missingQty = Number(row.missing_qty || 0);
  const ceiling = orderQty + missingQty;
  const receivedRaw = row.received_qty;
  const receivedEmpty =
    receivedRaw === null || receivedRaw === undefined || receivedRaw === "";
  const receivedQty = receivedEmpty ? null : Number(receivedRaw);
  const links = row.ocr_links || [];
  const ocrQty = links.reduce((sum, link) => sum + (Number(link.quantity) || 0), 0);
  const supplier = String(row.supplier || "").trim();
  const hasJanggi = Boolean(supplier && janggiSupplierSet.has(supplier));
  const gateBlocked = Boolean(row.receive_gate_blocked);

  if (status === "발주 옵션 연결" || status === "검수 필요" || gateBlocked) {
    keys.add("desk_status");
    if (status === "발주 옵션 연결") keys.add("option");
    if (status === "검수 필요" || gateBlocked) keys.add("received_qty");
  }

  // 발주 0 → 미송·교환만 남은 행은 검수 대상 아님 (게이트/옵션연결은 위에서 처리).
  if (!gateBlocked && orderQty < 1) return keys;

  // 장끼 있는데 발주≥1 이고 입고가 비었으면 검수.
  if (hasJanggi && (receivedEmpty || receivedQty === 0)) {
    keys.add("received_qty");
    keys.add("desk_status");
  }
  if (links.length > 0 && ocrQty > 0 && receivedQty != null && receivedQty !== ocrQty) {
    keys.add("received_qty");
  }
  // OCR 연결 수량이 발주+미송 상한을 넘으면 자동 입고 금지 신호.
  if (links.length > 0 && ocrQty > ceiling) {
    keys.add("received_qty");
    keys.add("desk_status");
  }
  return keys;
}

function rowNeedsDeskReview(row: DeskRow): boolean {
  if (row.row_status && row.row_status !== "active") return false;
  const status = String(row.desk_status || "");
  if (DESK_DONE.has(status)) return false;
  if (status === "발주 옵션 연결" || status === "검수 필요" || row.receive_gate_blocked) {
    return true;
  }
  return reviewHighlightKeys(row).size > 0;
}

/** KPI 카드 클릭 시 작업대 행을 고르는 화면 조건. 집계 로직은 바꾸지 않는다. */
export function rowMatchesDeskKpi(row: DeskRow, filter: DeskKpiFilter | null | undefined): boolean {
  if (!filter) return true;
  if (row.row_status && row.row_status !== "active") return false;
  const status = String(row.desk_status || "");
  if (filter === "linked") return Number(row.ocr_link_count) > 0;
  if (filter === "review") return rowNeedsDeskReview(row);
  if (filter === "unlinked") {
    if (Number(row.ocr_link_count) > 0) return false;
    if (DESK_DONE.has(status)) return false;
    if (Number(row.order_qty || 0) === 0 && status !== "발주 옵션 연결") return false;
    return rowNeedsDeskReview(row);
  }
  if (filter === "received") return status === "정상 입고";
  if (filter === "misong") return status === "미송";
  if (filter === "exchange") return status === "교환";
  return true;
}

/** Single-click replaces selection; Ctrl/Meta adds/toggles. Re-click sole item clears. */
function applyExclusiveSelect(current: string[], name: string, multi: boolean): string[] {
  if (multi) {
    return current.includes(name) ? current.filter((s) => s !== name) : [...current, name];
  }
  if (current.length === 1 && current[0] === name) return [];
  return [name];
}

export default function OrderDeskWorkbench({
  apiBase = API_BASE,
  orderId,
  orderFilename,
  documents: allDocuments,
  matchRunId,
  pipelineId,
  pipelineDocumentIds,
  exportId,
  onExportReady,
  onDeskStats,
  embedded = false,
  kpiFilter = null,
  onKpiFilterClear,
}: Props) {
  const documents = useMemo(() => {
    if (!pipelineDocumentIds?.length) return allDocuments;
    const allowed = new Set(pipelineDocumentIds);
    const filtered = allDocuments.filter((doc) => allowed.has(doc.id));
    return filtered.length ? filtered : allDocuments;
  }, [allDocuments, pipelineDocumentIds]);
  const [sheet, setSheet] = useState<Worksheet | null>(null);
  const [error, setError] = useState("");
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [selectedSuppliers, setSelectedSuppliers] = useState<string[]>([]);
  const [selectedProducts, setSelectedProducts] = useState<string[]>([]);
  const [productQuery, setProductQuery] = useState("");
  const [barcodeQuery, setBarcodeQuery] = useState("");
  const [optionQuery, setOptionQuery] = useState("");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [openFilter, setOpenFilter] = useState<"barcode" | "option" | null>(null);
  const [supplierSearch, setSupplierSearch] = useState("");
  const [productSearch, setProductSearch] = useState("");
  const [supplierStatusQuick, setSupplierStatusQuick] = useState<
    "" | "ok" | "review" | "missing_pdf"
  >("");
  /** 검수 완료 직후에는 자리를 유지하고, 다른 거래처를 고를 때 정상등록 순서로 옮긴다. */
  const [supplierSortHold, setSupplierSortHold] = useState<Record<
    string,
    SupplierStat["tone"]
  > | null>(null);
  const supplierToneSeenRef = useRef<Map<string, SupplierStat["tone"]>>(new Map());
  const [unregSelectedKey, setUnregSelectedKey] = useState<string | null>(null);
  const [unregSearch, setUnregSearch] = useState("");
  const [unregScope, setUnregScope] = useState<"current" | "all" | "other">("current");
  const [unregCandidates, setUnregCandidates] = useState<OptionCandidate[]>([]);
  const [unregBusy, setUnregBusy] = useState(false);
  const [selectedRowId, setSelectedRowId] = useState<string | null>(null);
  const [pdfDocId, setPdfDocId] = useState<string>("");
  const [pageNumber, setPageNumber] = useState(1);
  const [zoom, setZoom] = useState(100);
  const [pdfCollapsed, setPdfCollapsed] = useState(false);
  /** Left janggi rail width (replaces old nav sidebar space). */
  const [pdfRailWidth, setPdfRailWidth] = useState(360);
  /** Right filter pane width (supplier + product slicers). */
  const [slicerPaneWidth, setSlicerPaneWidth] = useState(232);
  /** Top (supplier) slicer height inside the right pane — taller default so more 거래처명 rows show. */
  /** 경계선을 직접 끌었을 때만 고정 높이. 없으면 거래처 목록 길이에 자동으로 맞춘다. */
  const [manualSlicer, setManualSlicer] = useState<{ orderId: string | null; height: number } | null>(
    null,
  );
  const supplierSlicerHeight = manualSlicer?.orderId === orderId ? manualSlicer.height : null;
  const [gridHeight, setGridHeight] = useState(() =>
    typeof window !== "undefined" ? Math.max(360, window.innerHeight - 200) : 520,
  );
  const [showExtraCols, setShowExtraCols] = useState(false);
  const [ocrDetail, setOcrDetail] = useState<OcrLink | null>(null);
  const [candidates, setCandidates] = useState<OptionCandidate[]>([]);
  const [candidateBusy, setCandidateBusy] = useState(false);
  const [linkBusy, setLinkBusy] = useState(false);
  const [exportBusy, setExportBusy] = useState(false);
  const [misongPopupOpen, setMisongPopupOpen] = useState(false);
  const [misongCopyState, setMisongCopyState] = useState<"idle" | "copied" | "error">("idle");
  const [checkedMisongSuppliers, setCheckedMisongSuppliers] = useState<Set<string>>(() => new Set());
  const [misongDownloadBusy, setMisongDownloadBusy] = useState(false);
  const [ocrEditBusy, setOcrEditBusy] = useState(false);
  const [ocrDraft, setOcrDraft] = useState({
    product_name: "",
    color: "",
    size: "",
    quantity: "",
  });
  const [pdfOcrRows, setPdfOcrRows] = useState<OcrLink[]>([]);
  const [similarityByOcrKey, setSimilarityByOcrKey] = useState<Record<string, SimilarityPair>>(
    {},
  );
  const [activeCell, setActiveCell] = useState<{ row: number; col: number } | null>(null);
  const [localExportId, setLocalExportId] = useState<string | null>(exportId ?? null);
  const [deskReceivedTotal, setDeskReceivedTotal] = useState<number | null>(null);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** 아직 서버로 보내지 않은 입력. 저장이 확인될 때까지 버리지 않는다. */
  const pendingPatchesRef = useRef<Map<string, CellPatch>>(new Map());
  /** 지금 서버로 보내는 중인 입력. */
  const inFlightPatchesRef = useRef<Map<string, CellPatch>>(new Map());
  const savingRef = useRef<Promise<boolean> | null>(null);
  const revisionRef = useRef(0);
  const orderIdRef = useRef(orderId);
  /** Manual PDF dropdown — keep while the selected row stays on the same supplier. */
  const supplierPdfLock = useRef(false);
  const supplierPdfLockName = useRef("");
  const filteredRowsRef = useRef<DeskRow[]>([]);
  const deskRootRef = useRef<HTMLDivElement | null>(null);
  const filterPanelRef = useRef<HTMLDivElement | null>(null);
  const railDragRef = useRef<{ startX: number; startW: number } | null>(null);
  const slicerWidthDragRef = useRef<{ startX: number; startW: number } | null>(null);
  const slicerHeightDragRef = useRef<{ startY: number; startH: number } | null>(null);
  const slicersPaneRef = useRef<HTMLElement | null>(null);

  const selectedRow = useMemo(
    () => sheet?.rows.find((r) => r.row_id === selectedRowId) ?? null,
    [sheet, selectedRowId],
  );

  const unsavedPatches = useCallback(
    () =>
      [...inFlightPatchesRef.current.values(), ...pendingPatchesRef.current.values()].filter(
        (patch) => patch.order_id === orderIdRef.current,
      ),
    [],
  );

  const applyServerSheet = useCallback(
    (data: Worksheet) => {
      revisionRef.current = data.revision;
      setSheet(overlayUnsaved(data, unsavedPatches()));
    },
    [unsavedPatches],
  );

  const loadSheet = useCallback(async () => {
    if (!orderId) return;
    setError("");
    for (let attempt = 0; attempt < 3; attempt += 1) {
      const response = await fetch(`${apiBase}/api/orders/${orderId}/worksheet?enrich=true`);
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = (await response.json()) as Worksheet;
      if (orderIdRef.current !== orderId) return;
      // 불러오는 사이 저장이 끝났으면 이 응답은 옛날 값이다 — 다시 읽는다.
      if (data.revision < revisionRef.current && attempt < 2) continue;
      applyServerSheet(data);
      return;
    }
  }, [apiBase, orderId, applyServerSheet]);

  useEffect(() => {
    orderIdRef.current = orderId;
    revisionRef.current = 0;
    if (!orderId) {
      setSheet(null);
      setSupplierSortHold(null);
      supplierToneSeenRef.current = new Map();
      return;
    }
    setSupplierSortHold(null);
    supplierToneSeenRef.current = new Map();
    void loadSheet().catch((err: unknown) =>
      setError(err instanceof Error ? err.message : "워크시트를 불러오지 못했습니다."),
    );
  }, [orderId, loadSheet]);

  // Rematch / pipeline refresh must re-pull enrich=true so 입고수량·OCR연결이 다시 보인다.
  useEffect(() => {
    if (!orderId) return;
    if (!matchRunId && !pipelineId) return;
    void loadSheet().catch(() => undefined);
  }, [orderId, matchRunId, pipelineId, loadSheet]);

  useEffect(() => {
    setLocalExportId(exportId ?? null);
    if (!exportId) setDeskReceivedTotal(null);
  }, [exportId]);

  useEffect(() => {
    const onDocClick = (event: MouseEvent) => {
      if (!filterPanelRef.current) return;
      if (!filterPanelRef.current.contains(event.target as Node)) {
        setOpenFilter(null);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  // Fill remaining viewport: sheet height tracks the grid box (wrap minus defect strip).
  useEffect(() => {
    const wrap = filterPanelRef.current;
    if (!wrap || typeof ResizeObserver === "undefined") return;
    const apply = () => {
      const gridEl = wrap.querySelector(".order-desk-grid") as HTMLElement | null;
      const h = Math.floor((gridEl ?? wrap).getBoundingClientRect().height);
      if (h >= 200) setGridHeight(h);
    };
    apply();
    const ro = new ResizeObserver(() => apply());
    ro.observe(wrap);
    const gridEl = wrap.querySelector(".order-desk-grid");
    if (gridEl) ro.observe(gridEl);
    window.addEventListener("resize", apply);
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", apply);
    };
  }, [embedded, orderId, sheet?.rows?.length]);

  const supplierStats = useMemo<SupplierStat[]>(() => {
    if (!sheet) return [];
    const apiByName = new Map(
      (sheet.supplier_statuses || []).map((item) => [item.name, item] as const),
    );
    const names =
      (sheet.suppliers || []).length > 0
        ? sheet.suppliers
        : Array.from(apiByName.keys());
    const janggiNames = names.filter((name) => {
      const api = apiByName.get(name);
      return Boolean(findPdfForSupplier(documents, name) || api?.has_pdf || api?.has_ocr);
    });
    setJanggiSupplierSet(janggiNames);
    // Desk yellow rows + 서버 pending/미등록/미착수(장끼 있는데 연결 0).
    return names.map((name) => {
      const api = apiByName.get(name);
      const rows = sheet.rows.filter(
        (r) => String(r.supplier || "") === name && (!r.row_status || r.row_status === "active"),
      );
      const hasPdf =
        Boolean(findPdfForSupplier(documents, name)) || Boolean(api?.has_pdf);
      const deskReview = rows.filter((r) => rowNeedsDeskReview(r)).length;
      const unregistered = api?.unregistered_count || 0;
      // 사이드바 노랑 = 실제 검수 행만. 미등록 OCR은 건수만 별도 표시(정상등록을 막지 않음).
      let tone: SupplierStat["tone"] = "missing";
      if (!hasPdf && !api?.has_ocr) {
        tone = "missing";
      } else if (deskReview > 0) {
        tone = "review";
      } else {
        tone = "ok";
      }
      return {
        name,
        total: rows.length || api?.total || 0,
        review: tone === "review" ? deskReview : 0,
        unregistered,
        tone,
        label: tone === "ok" ? "정상등록" : tone === "missing" ? "장끼없음" : "검수필요",
      };
    });
  }, [sheet, documents]);

  useLayoutEffect(() => {
    const seen = supplierToneSeenRef.current;
    const working = new Set(selectedSuppliers);
    const rowSupplier = String(selectedRow?.supplier || "").trim();
    if (!working.size && rowSupplier) working.add(rowSupplier);

    let completedWorkingSupplier = false;
    if (seen.size > 0) {
      for (const item of supplierStats) {
        const wasWorking =
          working.has(item.name) ||
          [...working].some((name) => suppliersMatchLabel(name, item.name));
        if (seen.get(item.name) === "review" && item.tone === "ok" && wasWorking) {
          completedWorkingSupplier = true;
          break;
        }
      }
    }

    if (completedWorkingSupplier && supplierSortHold == null) {
      const snapshot: Record<string, SupplierStat["tone"]> = {};
      for (const item of supplierStats) {
        snapshot[item.name] = seen.get(item.name) ?? item.tone;
      }
      setSupplierSortHold(snapshot);
      // 자리 고정이 반영되기 전에는 이전 상태를 유지한다. 개발 모드의 이펙트 재실행에서도 완료를 놓치지 않는다.
      return;
    }

    const nextSeen = new Map<string, SupplierStat["tone"]>();
    for (const item of supplierStats) nextSeen.set(item.name, item.tone);
    supplierToneSeenRef.current = nextSeen;
  }, [supplierStats, selectedSuppliers, selectedRow, supplierSortHold]);

  const visibleUnregistered = useMemo(() => {
    const all = sheet?.unregistered_ocr_products || [];
    if (!selectedSuppliers.length) return all;
    return all.filter((item) =>
      selectedIncludesSupplier(selectedSuppliers, String(item.supplier || "")),
    );
  }, [sheet, selectedSuppliers]);

  const selectedUnregistered = useMemo(() => {
    if (!unregSelectedKey) return null;
    return (
      visibleUnregistered.find(
        (item) => `${item.document_id}::${item.row_id}` === unregSelectedKey,
      ) || null
    );
  }, [visibleUnregistered, unregSelectedKey]);

  // 검수 대상 OCR ↔ 발주 옵션 유사도 (엑셀 행 + 장끼 bbox 동일 색).
  useEffect(() => {
    if (!orderId || (!pdfOcrRows.length && !visibleUnregistered.length)) {
      setSimilarityByOcrKey({});
      return;
    }
    type SimTarget = {
      key: string;
      supplier: string | null;
      product_name: string | null;
      color: string | null;
      size: string | null;
    };
    const targets: SimTarget[] = [];
    const seen = new Set<string>();
    const scopeSupplier =
      String(selectedRow?.supplier || selectedSuppliers[0] || "").trim() || null;

    for (const item of visibleUnregistered.slice(0, 8)) {
      const key = `${item.document_id}::${item.row_id}`;
      if (seen.has(key)) continue;
      seen.add(key);
      targets.push({
        key,
        supplier: String(item.supplier || scopeSupplier || "") || null,
        product_name: item.product_name || null,
        color: item.color || null,
        size: item.size || null,
      });
    }

    // 페이지 OCR: 아직 연결 안 됐거나, 연결된 행이 검수 필요인 경우 유사도 표시.
    for (const row of pdfOcrRows.slice(0, 10)) {
      const key = `${row.document_id}::${row.row_id}`;
      if (seen.has(key)) continue;
      const linkedRows = (sheet?.rows || []).filter((r) =>
        (r.ocr_links || []).some(
          (l) => l.row_id === row.row_id || (l.document_id === row.document_id && l.row_id === row.row_id),
        ),
      );
      const needsReview =
        !linkedRows.length || linkedRows.some((r) => rowNeedsDeskReview(r));
      if (!needsReview) continue;
      seen.add(key);
      targets.push({
        key,
        supplier: scopeSupplier,
        product_name: row.product_name || null,
        color: row.color || null,
        size: row.size || null,
      });
    }

    if (!targets.length) {
      setSimilarityByOcrKey({});
      return;
    }

    let cancelled = false;
    void (async () => {
      const scored: Array<{ key: string; pair: Omit<SimilarityPair, "color"> }> = [];
      await Promise.all(
        targets.map(async (item) => {
          try {
            const response = await fetch(`${apiBase}/api/orders/option-suggestions`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                order_id: orderId,
                supplier: item.supplier,
                product_name: item.product_name,
                color: item.color,
                size: item.size,
                limit: 3,
                supplier_scope: "current",
              }),
            });
            if (!response.ok) return;
            const data = (await response.json()) as { candidates?: OptionCandidate[] };
            const best = (data.candidates || [])[0];
            const score = Number(best?.score || 0);
            if (!best || best.excel_row == null || score < 0.4) return;
            scored.push({
              key: item.key,
              pair: {
                excel_row: Number(best.excel_row),
                option: String(best.option || ""),
                product_name: String(best.product_name || ""),
                score,
              },
            });
          } catch {
            /* ignore */
          }
        }),
      );
      if (cancelled) return;
      // 같은 발주 옵션(excel_row)은 동일 색 — OCR·그리드가 한 쌍으로 보이게.
      const colorByExcel = new Map<number, string>();
      let colorIdx = 0;
      const next: Record<string, SimilarityPair> = {};
      for (const item of scored.sort((a, b) => b.pair.score - a.pair.score)) {
        const excel = item.pair.excel_row;
        if (excel == null) continue;
        if (!colorByExcel.has(excel)) {
          colorByExcel.set(excel, SIM_COLORS[colorIdx % SIM_COLORS.length]);
          colorIdx += 1;
        }
        next[item.key] = { ...item.pair, color: colorByExcel.get(excel) || SIM_COLORS[0] };
      }
      setSimilarityByOcrKey(next);
    })();
    return () => {
      cancelled = true;
    };
  }, [
    apiBase,
    orderId,
    visibleUnregistered,
    pdfOcrRows,
    selectedSuppliers,
    selectedRow,
    sheet,
  ]);

  const openPdfDocument = useCallback(
    (docId: string, page = 1) => {
      if (!docId) {
        setPdfDocId("");
        return;
      }
      setPdfDocId(docId);
      setPageNumber(page);
      void fetch(`${apiBase}/api/pdfs/${docId}/render?dpi=200`, { method: "POST" }).catch(
        () => undefined,
      );
    },
    [apiBase],
  );

  const syncPdfToSupplier = useCallback(
    (supplier: string, preferDocId?: string | null) => {
      const name = supplier.trim();
      if (!name) {
        setPdfDocId("");
        return;
      }
      if (preferDocId) {
        const known = documents.find((d) => d.id === preferDocId);
        // Prefer linked doc only when it actually belongs to this supplier (or compound).
        if (known && pdfMatchesSupplier(known, name)) {
          openPdfDocument(known.id);
          return;
        }
      }
      const matched = findPdfForSupplier(documents, name);
      if (matched) openPdfDocument(matched.id);
      else setPdfDocId("");
    },
    [documents, openPdfDocument],
  );

  const syncPdfForSuppliers = useCallback(
    (suppliers: string[]) => {
      supplierPdfLock.current = false;
      supplierPdfLockName.current = "";
      if (suppliers.length === 1) {
        syncPdfToSupplier(suppliers[0]);
        return;
      }
      if (suppliers.length > 1) {
        const options = suppliers
          .map((s) => findPdfForSupplier(documents, s))
          .filter((d): d is PdfDoc => Boolean(d));
        if (options.length === 1) {
          openPdfDocument(options[0].id);
        } else if (options.length > 1) {
          const stillValid = options.some((d) => d.id === pdfDocId);
          if (!stillValid) openPdfDocument(options[0].id);
        } else {
          setPdfDocId("");
        }
      }
    },
    [documents, openPdfDocument, pdfDocId, syncPdfToSupplier],
  );

  const flushPendingNowRef = useRef<() => Promise<boolean>>(() => Promise.resolve(true));

  const setSuppliersAndSync = useCallback(
    (next: string[]) => {
      // 거래처 전환 전에 입고수량 등 pending 저장을 즉시 flush (디바운스 유실 방지).
      void flushPendingNowRef.current();
      const selectionChanged =
        next.length !== selectedSuppliers.length ||
        next.some((name) => !selectedSuppliers.includes(name));
      if (selectionChanged) setSupplierSortHold(null);
      setSelectedSuppliers(next);
      setActiveCell(null);
      setUnregSelectedKey(null);

      let nextRow: DeskRow | null = null;
      if (sheet) {
        const prevRow = selectedRowId
          ? sheet.rows.find((r) => r.row_id === selectedRowId) || null
          : null;
        if (next.length === 0) {
          nextRow = prevRow;
        } else if (prevRow && next.includes(String(prevRow.supplier || ""))) {
          nextRow = prevRow;
        } else if (next.length === 1) {
          nextRow =
            sheet.rows.find(
              (r) => r.row_status === "active" && String(r.supplier || "") === next[0],
            ) || null;
        }
      }

      setSelectedRowId(nextRow ? String(nextRow.row_id) : null);
      setOcrDetail(nextRow?.ocr_links?.[0] || null);
      if (nextRow) {
        syncPdfToSupplier(
          String(nextRow.supplier || ""),
          nextRow.ocr_links?.[0]?.document_id,
        );
      } else {
        syncPdfForSuppliers(next);
      }

    },
    [sheet, selectedRowId, selectedSuppliers, syncPdfForSuppliers, syncPdfToSupplier],
  );

  const focusDeskRow = useCallback(
    (row: DeskRow | null | undefined) => {
      if (!row?.row_id) return;
      const rowId = String(row.row_id);
      const supplier = String(row.supplier || "").trim();
      const links = row.ocr_links || [];
      const keepPdf =
        supplierPdfLock.current &&
        suppliersMatchLabel(supplierPdfLockName.current, supplier);
      if (!keepPdf) {
        supplierPdfLock.current = false;
        supplierPdfLockName.current = "";
      }
      setSelectedRowId(rowId);
      setUnregSelectedKey(null);
      setOcrDetail(links[0] || null);
      if (!keepPdf) {
        syncPdfToSupplier(supplier, links[0]?.document_id);
      }
    },
    [syncPdfToSupplier],
  );

  // Hard guard: never leave OCR detail from another supplier on screen.
  useEffect(() => {
    if (!selectedRow) {
      if (!unregSelectedKey) setOcrDetail(null);
      return;
    }
    const supplier = String(selectedRow.supplier || "").trim();
    const links = selectedRow.ocr_links || [];
    setOcrDetail((prev) => {
      if (!prev) return links[0] || null;
      if (unregSelectedKey) return prev;
      if (links.some((l) => l.row_id === prev.row_id || l.match_id === prev.match_id)) {
        return prev;
      }
      // Stale OCR from another supplier / row.
      return links[0] || null;
    });
    if (!supplierPdfLock.current) {
      syncPdfToSupplier(supplier, links[0]?.document_id);
    }
  }, [selectedRow, unregSelectedKey, syncPdfToSupplier]);

  useEffect(() => {
    if (!ocrDetail) {
      setOcrDraft({ product_name: "", color: "", size: "", quantity: "" });
      return;
    }
    setOcrDraft({
      product_name: String(ocrDetail.product_name ?? ""),
      color: String(ocrDetail.color ?? ""),
      size: String(ocrDetail.size ?? ""),
      quantity:
        ocrDetail.quantity === null || ocrDetail.quantity === undefined
          ? ""
          : String(ocrDetail.quantity),
    });
  }, [ocrDetail]);

  useEffect(() => {
    if (!pdfDocId) {
      setPdfOcrRows([]);
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const response = await fetch(
          `${apiBase}/api/ocr/reviews/${pdfDocId}?dpi=200&source=rendered&page_number=${pageNumber}`,
        );
        if (!response.ok) return;
        const data = await response.json();
        const rows = ((data.rows || []) as Array<Record<string, unknown>>)
          .filter((row) => row.row_candidate_status === "candidate" || row.is_product_row_candidate)
          .map((row) => {
            const fields = (row.fields || {}) as Record<string, { value?: unknown }>;
            const sourcePage = (row.source_page || {}) as Record<string, unknown>;
            const rawBbox = row.bbox;
            const bbox =
              Array.isArray(rawBbox) && rawBbox.length >= 4
                ? rawBbox.map((n) => Number(n))
                : null;
            return {
              document_id: pdfDocId,
              row_id: String(row.row_id || ""),
              filename: String(data.filename || ""),
              product_name: String(fields.product_name?.value ?? row.product_name ?? ""),
              color: String(fields.color?.value ?? row.color ?? ""),
              size: String(fields.size?.value ?? row.size ?? ""),
              quantity:
                (fields.quantity?.value as number | null | undefined) ??
                (row.quantity as number | null | undefined) ??
                null,
              combined_text: String(row.combined_text || ""),
              status: String(row.row_type || ""),
              bbox,
              image_width: Number(sourcePage.image_width || data.image_width || 0) || undefined,
              image_height: Number(sourcePage.image_height || data.image_height || 0) || undefined,
            } satisfies OcrLink;
          });
        if (!cancelled) setPdfOcrRows(rows);
      } catch {
        if (!cancelled) setPdfOcrRows([]);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [apiBase, pdfDocId, pageNumber]);

  const productStats = useMemo(() => {
    if (!sheet) return [] as Array<{ name: string; total: number }>;
    const counts = new Map<string, number>();
    for (const row of sheet.rows) {
      if (row.row_status !== "active") continue;
      if (!rowMatchesDeskKpi(row, kpiFilter)) continue;
      if (
        selectedSuppliers.length &&
        !selectedIncludesSupplier(selectedSuppliers, String(row.supplier || ""))
      ) {
        continue;
      }
      const name = String(row.product_name || "").trim() || "(상품명 없음)";
      counts.set(name, (counts.get(name) || 0) + 1);
    }
    return [...counts.entries()]
      .map(([name, total]) => ({ name, total }))
      .sort((a, b) => a.name.localeCompare(b.name, "ko"));
  }, [sheet, selectedSuppliers, kpiFilter]);

  const productFilterOptions = useMemo(() => {
    const q = productSearch.trim().toLowerCase();
    if (!q) return productStats;
    return productStats.filter((p) => p.name.toLowerCase().includes(q));
  }, [productStats, productSearch]);

  const kpiSupplierNames = useMemo(() => {
    if (!kpiFilter || !sheet) return null;
    const names = new Set<string>();
    for (const row of sheet.rows) {
      if (!rowMatchesDeskKpi(row, kpiFilter)) continue;
      const name = String(row.supplier || "").trim();
      if (name) names.add(name);
    }
    return names;
  }, [sheet, kpiFilter]);

  const supplierFilterOptions = useMemo(() => {
    const q = supplierSearch.trim().toLowerCase();
    const filtered = supplierStats.filter((s) => {
      const tone = supplierToneForSort(s, supplierSortHold);
      if (supplierStatusQuick === "ok" && tone !== "ok") return false;
      if (supplierStatusQuick === "review" && tone !== "review") return false;
      if (supplierStatusQuick === "missing_pdf" && tone !== "missing") return false;
      if (q && !s.name.toLowerCase().includes(q)) return false;
      if (kpiSupplierNames && !kpiSupplierNames.has(s.name)) return false;
      return true;
    });
    // 장끼없음은 항상 하단 (검수필요 → 정상등록 → 장끼없음).
    // 방금 검수를 마친 거래처는 다른 거래처를 고를 때까지 이전 자리에 둔다.
    return sortSupplierStats(filtered, supplierSortHold);
  }, [supplierStats, supplierSearch, supplierStatusQuick, supplierSortHold, kpiSupplierNames]);

  const misongConfirmSuppliers = useMemo(() => {
    const forceZero = (name: string) => {
      const key = name.replace(/\s+/g, "").toLowerCase();
      return key === "설화" || key === "바이엘르협력업체";
    };
    const fromApi = (sheet?.misong_confirm_suppliers || []).filter((n) => !forceZero(String(n)));
    if (fromApi.length) return fromApi;
    // Fallback: 장끼없음 + 발주수량>0 (설화·바이엘르협력업체 제외)
    const missing = (sheet?.supplier_statuses || []).filter((s) => s.status === "missing_pdf");
    const names: string[] = [];
    for (const item of missing) {
      const name = String(item.name || "").trim();
      if (!name || forceZero(name)) continue;
      const hasQty = (sheet?.rows || []).some((row) => {
        if (row.row_status !== "active") return false;
        if (String(row.supplier || "").trim() !== name) return false;
        return Number(row.order_qty || 0) > 0;
      });
      if (hasQty) names.push(name);
    }
    return names;
  }, [sheet]);

  const misongConfirmText = useMemo(
    () => misongConfirmSuppliers.join("\n"),
    [misongConfirmSuppliers],
  );

  useEffect(() => {
    setCheckedMisongSuppliers((prev) => {
      const next = new Set<string>();
      for (const name of prev) {
        if (misongConfirmSuppliers.includes(name)) next.add(name);
      }
      return next;
    });
  }, [misongConfirmSuppliers]);

  const toggleMisongSupplier = useCallback((name: string) => {
    setCheckedMisongSuppliers((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }, []);

  const copyMisongConfirm = useCallback(async () => {
    if (!misongConfirmText) return;
    try {
      await navigator.clipboard.writeText(misongConfirmText);
      setMisongCopyState("copied");
      window.setTimeout(() => setMisongCopyState("idle"), 1500);
    } catch {
      setMisongCopyState("error");
      window.setTimeout(() => setMisongCopyState("idle"), 2000);
    }
  }, [misongConfirmText]);

  const downloadMisongCsv = useCallback(async () => {
    if (!orderId) return;
    setMisongDownloadBusy(true);
    setError("");
    try {
      if (!(await flushPendingNowRef.current())) {
        throw new Error("저장되지 않은 입력이 있습니다. 저장된 뒤 다시 시도하세요.");
      }
      let receivingRunId: string | undefined;
      if (pipelineId) {
        const refresh = await fetch(
          `${apiBase}/api/receiving/pipelines/${pipelineId}/refresh?rematch=false`,
          { method: "POST" },
        );
        if (refresh.ok) {
          const refreshed = (await refresh.json()) as {
            pipeline?: { receiving_run_id?: string };
            receiving_run_id?: string;
          };
          const pipe = refreshed.pipeline || refreshed;
          receivingRunId = String(pipe.receiving_run_id || "") || undefined;
        }
      }
      const keep = misongConfirmSuppliers.filter((name) => checkedMisongSuppliers.has(name));
      const zero = misongConfirmSuppliers.filter((name) => !checkedMisongSuppliers.has(name));
      const response = await fetch(`${apiBase}/api/orders/${orderId}/misong-export`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          keep_suppliers: keep,
          zero_suppliers: zero,
          receiving_run_id: receivingRunId || null,
        }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = (await response.json()) as { export_id?: string };
      const id = String(data.export_id || "");
      if (!id) throw new Error("misong export_id가 없습니다.");
      const fileRes = await fetch(exportDownloadUrl(apiBase, id, "misong_csv"));
      if (!fileRes.ok) throw new Error(await responseMessage(fileRes));
      const blob = await fileRes.blob();
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = `misong${exportDateStamp()}.csv`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(objectUrl);
      await loadSheet();
    } catch (err) {
      setError(err instanceof Error ? err.message : "misong 엑셀 다운로드 실패");
    } finally {
      setMisongDownloadBusy(false);
    }
  }, [
    apiBase,
    checkedMisongSuppliers,
    loadSheet,
    misongConfirmSuppliers,
    orderId,
    pipelineId,
  ]);

  // Always show full 교환/불량교환 list — not scoped by supplier filter.
  const defectExchangeRows = useMemo(() => {
    if (!sheet) return [];
    return sheet.rows
      .filter((row) => {
        if (row.row_status && row.row_status !== "active") return false;
        const orderQty = Number(row.order_qty || 0);
        const missingQty = Number(row.missing_qty || 0);
        const receivedQty = Number(row.received_qty || 0);
        const excess = receivedQty - (orderQty + missingQty);
        return receivedQty >= 1 && excess > 0;
      })
      .map((row) => {
        const orderQty = Number(row.order_qty || 0);
        const missingQty = Number(row.missing_qty || 0);
        const receivedQty = Number(row.received_qty || 0);
        return {
          row_id: String(row.row_id),
          excel_row: row.excel_row as number | undefined,
          supplier: String(row.supplier || ""),
          product_name: String(row.product_name || ""),
          option: String(row.option || ""),
          received_qty: receivedQty,
          defect_qty: receivedQty - (orderQty + missingQty),
          label: "불량교환",
        };
      });
  }, [sheet]);

  // OCR 음수/교환차감으로 desk_status가 교환인 행 — 불량교환과 같은 스트립 UI.
  const exchangeProcessRows = useMemo(() => {
    if (!sheet) return [];
    return sheet.rows
      .filter((row) => {
        if (row.row_status && row.row_status !== "active") return false;
        return String(row.desk_status || "") === "교환";
      })
      .map((row) => ({
        row_id: String(row.row_id),
        excel_row: row.excel_row as number | undefined,
        supplier: String(row.supplier || ""),
        product_name: String(row.product_name || ""),
        option: String(row.option || ""),
        exchange_qty: Number(row.exchange_qty || 0),
        label: "교환 처리",
      }));
  }, [sheet]);

  const similarityByExcelRow = useMemo(() => {
    const map = new Map<number, SimilarityPair>();
    for (const pair of Object.values(similarityByOcrKey)) {
      if (pair.excel_row == null) continue;
      const prev = map.get(pair.excel_row);
      if (!prev || pair.score > prev.score) map.set(pair.excel_row, pair);
    }
    return map;
  }, [similarityByOcrKey]);

  const filteredRows = useMemo(() => {
    if (!sheet) return [];
    const q = search.trim().toLowerCase();
    const productQ = productQuery.trim().toLowerCase();
    const barcodeQ = barcodeQuery.trim().toLowerCase();
    const optionQ = optionQuery.trim().toLowerCase();
    return sheet.rows.filter((row) => {
      if (row.row_status && row.row_status !== "active" && statusFilter !== "cancelled") {
        if (statusFilter !== "all") return false;
      }
      if (
        selectedSuppliers.length &&
        !selectedIncludesSupplier(selectedSuppliers, String(row.supplier || ""))
      ) {
        return false;
      }
      if (!rowMatchesDeskKpi(row, kpiFilter)) return false;
      if (selectedProducts.length) {
        const pname = String(row.product_name || "").trim() || "(상품명 없음)";
        if (!selectedProducts.includes(pname)) return false;
      }
      if (productQ && !String(row.product_name || "").toLowerCase().includes(productQ)) return false;
      if (barcodeQ && !String(row.barcode || "").toLowerCase().includes(barcodeQ)) return false;
      if (optionQ && !String(row.option || "").toLowerCase().includes(optionQ)) return false;
      if (statusFilter && statusFilter !== "all") {
        if (statusFilter === "cancelled" && row.row_status === "active") return false;
        if (statusFilter === "linked" && !(Number(row.ocr_link_count) > 0)) return false;
        if (statusFilter === "review" && row.desk_status !== "검수 필요") return false;
        if (statusFilter === "reviewed" && row.desk_status !== "검수 완료") return false;
        if (statusFilter === "received" && row.desk_status !== "정상 입고") return false;
        if (statusFilter === "misong" && row.desk_status !== "미송") return false;
      }
      if (!q) return true;
      const blob = [
        row.barcode,
        row.supplier,
        row.product_name,
        row.option,
        row.option_memo2,
        row.option_memo3,
        row.desk_status,
      ]
        .map((v) => String(v ?? "").toLowerCase())
        .join(" ");
      return blob.includes(q);
    });
  }, [
    sheet,
    selectedSuppliers,
    selectedProducts,
    productQuery,
    barcodeQuery,
    optionQuery,
    search,
    statusFilter,
    kpiFilter,
  ]);

  // Grid cell index can stay put while filtered rows change — rebind selection/PDF/OCR.
  useEffect(() => {
    filteredRowsRef.current = filteredRows;
    if (activeCell == null) return;
    const row = filteredRows[activeCell.row];
    if (!row?.row_id) return;
    if (String(row.row_id) !== selectedRowId) {
      focusDeskRow(row);
      return;
    }
    if (supplierPdfLock.current) return;
    const supplier = String(row.supplier || "").trim();
    const prefer = row.ocr_links?.[0]?.document_id;
    const matched =
      (prefer && documents.find((d) => d.id === prefer)) ||
      findPdfForSupplier(documents, supplier);
    if (matched && matched.id !== pdfDocId) {
      syncPdfToSupplier(supplier, prefer);
    }
  }, [
    filteredRows,
    activeCell,
    selectedRowId,
    focusDeskRow,
    syncPdfToSupplier,
    documents,
    pdfDocId,
  ]);

  const pdfChoicesForSelection = useMemo(() => {
    const names = new Set<string>(selectedSuppliers);
    if (selectedRow?.supplier) names.add(String(selectedRow.supplier));
    if (!names.size) return documents;
    const ids = new Set<string>();
    const list: PdfDoc[] = [];
    for (const supplier of names) {
      for (const doc of findPdfsForSupplier(documents, supplier)) {
        if (!ids.has(doc.id)) {
          ids.add(doc.id);
          list.push(doc);
        }
      }
    }
    return list.length ? list : documents;
  }, [documents, selectedSuppliers, selectedRow]);

  const missingPdfSuppliers = useMemo(() => {
    return selectedSuppliers.filter((s) => !findPdfForSupplier(documents, s));
  }, [documents, selectedSuppliers]);

  /** 서버 응답(enrich=false)을 화면에 합친다. 입고수량·OCR연결과 저장 전 입력은 유지한다. */
  const mergeSavedSheet = useCallback(
    (data: Worksheet, patches: CellPatch[]) => {
      const editedByRow = new Map<string, Set<string>>();
      for (const patch of patches) {
        const fields = editedByRow.get(patch.row_id) || new Set<string>();
        fields.add(patch.field);
        editedByRow.set(patch.row_id, fields);
      }
      const unsaved = unsavedPatches();
      setSheet((prev) => {
        if (!prev) return data;
        const prevById = new Map(prev.rows.map((r) => [String(r.row_id), r]));
        const merged: Worksheet = {
          ...data,
          rows: data.rows.map((row) => {
            const old = prevById.get(String(row.row_id));
            if (!old) return row;
            const edited = editedByRow.get(String(row.row_id)) || new Set<string>();
            const pickQty = (field: "received_qty" | "missing_qty") => {
              if (edited.has(field)) return row[field];
              return row[field] != null && row[field] !== "" ? row[field] : old[field];
            };
            const oldStatus = String(old.desk_status || "");
            const newStatus = String(row.desk_status || "");
            let deskStatus = newStatus || oldStatus;
            if (!edited.has("received_qty") && !edited.has("missing_qty")) {
              if (oldStatus === "정상 입고" || oldStatus === "미송" || oldStatus === "교환") {
                deskStatus = oldStatus;
              } else if (
                newStatus === "검수 완료" &&
                ["검수 필요", "발주", "발주 옵션 연결", ""].includes(oldStatus)
              ) {
                deskStatus = "검수 완료";
              } else if (!newStatus || newStatus === "발주") {
                deskStatus = oldStatus || newStatus;
              }
            } else if (!newStatus) {
              deskStatus = oldStatus;
            }
            return {
              ...row,
              received_qty: pickQty("received_qty"),
              missing_qty: pickQty("missing_qty"),
              desk_status: deskStatus,
              ocr_links: (row.ocr_links && row.ocr_links.length
                ? row.ocr_links
                : old.ocr_links) as DeskRow["ocr_links"],
              ocr_link_count:
                Number(row.ocr_link_count || 0) > 0
                  ? Number(row.ocr_link_count)
                  : Number(old.ocr_link_count || 0),
            };
          }),
          supplier_statuses: data.supplier_statuses?.length
            ? data.supplier_statuses
            : prev.supplier_statuses,
          unregistered_ocr_products: data.unregistered_ocr_products?.length
            ? data.unregistered_ocr_products
            : prev.unregistered_ocr_products,
        };
        return overlayUnsaved(merged, unsaved);
      });
    },
    [unsavedPatches],
  );

  const sendPatches = useCallback(
    async (patches: CellPatch[]): Promise<Worksheet> => {
      const targetOrder = patches[0].order_id;
      const url = `${apiBase}/api/orders/${targetOrder}/worksheet`;
      let revision = orderIdRef.current === targetOrder ? revisionRef.current : null;
      for (let attempt = 0; ; attempt += 1) {
        const response = await fetch(`${url}/cells`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            patches: patches.map(({ row_id, field, value }) => ({ row_id, field, value })),
            expected_revision: revision,
            enrich: false,
          }),
        });
        if (response.ok) return (await response.json()) as Worksheet;
        if (response.status === 409 && attempt < 4) {
          // 다른 작업이 먼저 저장됨 — 입력을 버리지 않고 최신 revision으로 다시 보낸다.
          const latest = await fetch(`${url}?enrich=false`);
          if (!latest.ok) throw new Error(await responseMessage(latest));
          revision = ((await latest.json()) as Worksheet).revision;
          continue;
        }
        const message = await responseMessage(response);
        if (response.status === 422 || response.status === 404) throw new PatchRejectedError(message);
        throw new Error(message);
      }
    },
    [apiBase],
  );

  /** 저장은 항상 한 번에 하나씩. 저장 중에 들어온 입력은 이어서 보낸다. */
  const drainPatches = useCallback((): Promise<boolean> => {
    if (savingRef.current) return savingRef.current;
    if (!pendingPatchesRef.current.size) return Promise.resolve(true);
    const run = async () => {
      const rejected: string[] = [];
      const save = async (batch: CellPatch[]) => {
        const data = await sendPatches(batch);
        for (const patch of batch) {
          inFlightPatchesRef.current.delete(`${patch.row_id}::${patch.field}`);
        }
        if (orderIdRef.current !== batch[0].order_id) return;
        revisionRef.current = data.revision;
        mergeSavedSheet(data, batch);
      };
      try {
        setSaveState("saving");
        setError("");
        while (pendingPatchesRef.current.size) {
          const targetOrder = [...pendingPatchesRef.current.values()][0].order_id;
          const batch: CellPatch[] = [];
          for (const [key, patch] of [...pendingPatchesRef.current]) {
            if (patch.order_id !== targetOrder) continue;
            batch.push(patch);
            pendingPatchesRef.current.delete(key);
            inFlightPatchesRef.current.set(key, patch);
          }
          try {
            await save(batch);
          } catch (err) {
            if (!(err instanceof PatchRejectedError)) throw err;
            // 하나가 거부돼도 같이 보낸 나머지 입력은 저장한다.
            for (const patch of batch) {
              try {
                await save([patch]);
              } catch (inner) {
                if (!(inner instanceof PatchRejectedError)) throw inner;
                rejected.push(inner.message);
                inFlightPatchesRef.current.delete(`${patch.row_id}::${patch.field}`);
              }
            }
          }
        }
        if (rejected.length) {
          await loadSheet().catch(() => undefined);
          setSaveState("error");
          setError(rejected[0]);
          return false;
        }
        setSaveState("saved");
        return true;
      } catch (err) {
        // 연결 실패 등: 입력을 되돌리지 않고 보관했다가 다시 저장한다.
        for (const [key, patch] of inFlightPatchesRef.current) {
          if (!pendingPatchesRef.current.has(key)) pendingPatchesRef.current.set(key, patch);
        }
        inFlightPatchesRef.current.clear();
        setSaveState("error");
        setError(
          `저장 실패 — 입력값은 화면에 유지되며 자동으로 다시 저장합니다. (${
            err instanceof Error ? err.message : "연결 오류"
          })`,
        );
        if (saveTimer.current) clearTimeout(saveTimer.current);
        saveTimer.current = setTimeout(() => void flushPendingNowRef.current(), 4000);
        return false;
      } finally {
        savingRef.current = null;
      }
    };
    const task = run();
    savingRef.current = task;
    return task;
  }, [sendPatches, mergeSavedSheet, loadSheet]);

  const flushPendingNow = useCallback((): Promise<boolean> => {
    if (saveTimer.current) {
      clearTimeout(saveTimer.current);
      saveTimer.current = null;
    }
    return drainPatches();
  }, [drainPatches]);
  flushPendingNowRef.current = flushPendingNow;

  // 저장이 끝나지 않은 채 창을 닫으면 브라우저가 먼저 물어보게 한다.
  useEffect(() => {
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      if (pendingPatchesRef.current.size || inFlightPatchesRef.current.size) event.preventDefault();
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, []);

  const schedulePatch = useCallback(
    (rowId: string, field: string, value: unknown) => {
      if (!orderId) return;
      pendingPatchesRef.current.set(`${rowId}::${field}`, {
        order_id: orderId,
        row_id: rowId,
        field,
        value,
      });
      if (saveTimer.current) clearTimeout(saveTimer.current);
      setSaveState("saving");
      saveTimer.current = setTimeout(() => void flushPendingNowRef.current(), 80);
    },
    [orderId],
  );

  /** Mark row 검수완료 even when the committed value is unchanged (e.g. re-enter 0). */
  const markRowReviewed = useCallback(
    (row: DeskRow, committed?: { field: string; value: unknown }) => {
      if (!row?.row_id) return;
      if (!committed && !rowNeedsDeskReview(row)) return;
      const field =
        committed?.field ||
        (reviewHighlightKeys(row).has("received_qty")
          ? "received_qty"
          : reviewHighlightKeys(row).has("order_qty")
            ? "order_qty"
            : reviewHighlightKeys(row).has("missing_qty")
              ? "missing_qty"
              : "received_qty");
      const pendingKey = `${row.row_id}::${field}`;
      // Enter 확정 시 onChange가 먼저 넣은 최신 입고수량(예: 2)을
      // stale row(0)로 덮어쓰지 않는다. (거래처 전환 후 0으로 되돌아가는 원인)
      if (committed || !pendingPatchesRef.current.has(pendingKey)) {
        const latest =
          sheet?.rows.find((r) => String(r.row_id) === String(row.row_id)) || row;
        const raw = committed ? committed.value : latest[field];
        const value =
          QTY_KEYS.has(field) && (raw === null || raw === undefined || raw === "")
            ? 0
            : raw ?? 0;
        schedulePatch(String(row.row_id), field, value);
      }
      setSheet((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          rows: prev.rows.map((r) =>
            String(r.row_id) === String(row.row_id)
              ? { ...r, desk_status: "검수 완료", desk_reviewed: true }
              : r,
          ),
        };
      });
    },
    [schedulePatch, sheet],
  );

  useEffect(() => {
    if (!onDeskStats || !sheet) {
      onDeskStats?.({
        reviewNeeded: 0,
        unlinked: 0,
        linked: 0,
        defectExchange: 0,
        exchangeProcess: 0,
        receivedDone: 0,
        misongDone: 0,
      });
      return;
    }
    const active = sheet.rows.filter((r) => !r.row_status || r.row_status === "active");
    const linked = active.filter((r) => Number(r.ocr_link_count) > 0).length;
    const reviewNeeded = active.filter((r) => rowNeedsDeskReview(r)).length;
    const unlinked = active.filter((r) => {
      if (Number(r.ocr_link_count) > 0) return false;
      if (DESK_DONE.has(String(r.desk_status || ""))) return false;
      // 발주0·미송 대기는 미연결 검수 대상 아님
      if (Number(r.order_qty || 0) === 0 && r.desk_status !== "발주 옵션 연결") return false;
      return rowNeedsDeskReview(r);
    }).length;
    onDeskStats({
      reviewNeeded,
      unlinked,
      linked,
      defectExchange: defectExchangeRows.length,
      exchangeProcess: exchangeProcessRows.length,
      receivedDone: active.filter((r) => String(r.desk_status || "") === "정상 입고").length,
      misongDone: active.filter((r) => String(r.desk_status || "") === "미송").length,
    });
  }, [sheet, onDeskStats, defectExchangeRows, exchangeProcessRows]);

  const headerWithFilter = useCallback(
    (label: string, key: "barcode" | "option" | null, active: boolean) => (
      <span className="order-desk-colhead">
        <span>{label}</span>
        {key ? (
          <button
            type="button"
            className={`order-desk-colfilter ${active ? "is-active" : ""}`}
            aria-label={`${label} 필터`}
            onMouseDown={(e) => {
              e.preventDefault();
              e.stopPropagation();
              setOpenFilter((prev) => (prev === key ? null : key));
            }}
          >
            ▾
          </button>
        ) : null}
      </span>
    ),
    [],
  );

  const gridColumns = useMemo(() => {
    if (!sheet) return [];
    return sheet.columns
      .filter((col) => showExtraCols || CORE_COLUMN_KEYS.has(col.key))
      .map((col) => {
        const filterKey =
          col.key === "barcode" ? "barcode" : col.key === "option" ? "option" : null;
        const active =
          (filterKey === "barcode" && Boolean(barcodeQuery.trim())) ||
          (filterKey === "option" && Boolean(optionQuery.trim()));
        // react-datasheet-grid sizes from basis+grow+shrink.
        // basis:0 + grow:0 collapses every column to 0px (minWidth alone is not enough).
        const basis =
          col.key === "product_name"
            ? 180
            : col.key === "barcode"
              ? 120
              : col.key === "option"
                ? 110
                : col.key === "supplier"
                  ? 90
                  : col.key === "desk_status"
                    ? 90
                    : col.key === "ocr_link_count"
                      ? 72
                      : 68;
        const editable = col.key === "received_qty" ? true : col.editable;
        if (col.key === "option") {
          return {
            id: "option",
            title: headerWithFilter(col.label, filterKey, active),
            basis,
            minWidth: Math.min(basis, 64),
            grow: 1,
            shrink: 0,
            disabled: !editable,
            copyValue: ({ rowData }: { rowData: DeskRow }) => String(rowData.option ?? ""),
            pasteValue: ({ rowData, value }: { rowData: DeskRow; value: string }) => ({
              ...rowData,
              option: value,
            }),
            cellClassName: ({ rowData }: { rowData: DeskRow }) => {
              const excelRow = Number(rowData.excel_row);
              const sim = Number.isFinite(excelRow)
                ? similarityByExcelRow.get(excelRow)
                : undefined;
              const review = reviewHighlightKeys(rowData).has("option");
              const parts = ["order-desk-option-cell-wrap"];
              if (review) parts.push("order-desk-cell-review");
              if (sim) {
                const colorIdx = Math.max(0, SIM_COLORS.indexOf(sim.color));
                parts.push(`order-desk-cell-sim order-desk-cell-sim-${colorIdx}`);
              }
              return parts.join(" ");
            },
            component: ({
              rowData,
              focus,
              active,
              setRowData,
            }: {
              rowData: DeskRow;
              focus: boolean;
              active: boolean;
              setRowData: (row: DeskRow) => void;
            }) => {
              const excelRow = Number(rowData.excel_row);
              const sim = Number.isFinite(excelRow)
                ? similarityByExcelRow.get(excelRow)
                : undefined;
              if (focus && editable) {
                return (
                  <input
                    className="order-desk-option-input"
                    autoFocus
                    value={String(rowData.option ?? "")}
                    onChange={(e) => setRowData({ ...rowData, option: e.target.value })}
                  />
                );
              }
              return (
                <div
                  className={`order-desk-option-cell${active ? " is-active" : ""}`}
                  style={
                    sim
                      ? {
                          color: sim.color,
                          boxShadow: `inset 3px 0 0 ${sim.color}`,
                        }
                      : undefined
                  }
                >
                  <span>{String(rowData.option ?? "") || "—"}</span>
                  {sim ? (
                    <em className="order-desk-sim-pct" style={{ color: sim.color }}>
                      유사도 {Math.round(sim.score * 100)}%
                    </em>
                  ) : null}
                </div>
              );
            },
          };
        }
        return {
          ...keyColumn(
            col.key,
            QTY_KEYS.has(col.key)
              ? intColumn
              : createTextColumn({ placeholder: editable ? "입력" : "" }),
          ),
          title: headerWithFilter(col.label, filterKey, active),
          disabled: !editable,
          basis,
          minWidth: Math.min(basis, 64),
          grow: col.key === "product_name" ? 1 : 0,
          shrink: 0,
          cellClassName: ({ rowData }: { rowData: DeskRow }) => {
            const parts: string[] = [];
            if (reviewHighlightKeys(rowData).has(col.key)) {
              parts.push("order-desk-cell-review");
            }
            if (col.key === "desk_status" && String(rowData.desk_status || "") === "교환") {
              parts.push("order-desk-cell-exchange");
            }
            if (col.key === "product_name") {
              const excelRow = Number(rowData.excel_row);
              const sim = Number.isFinite(excelRow)
                ? similarityByExcelRow.get(excelRow)
                : undefined;
              if (sim) {
                const colorIdx = Math.max(0, SIM_COLORS.indexOf(sim.color));
                parts.push(`order-desk-cell-sim order-desk-cell-sim-${colorIdx}`);
              }
            }
            return parts.length ? parts.join(" ") : undefined;
          },
        };
      });
  }, [sheet, showExtraCols, barcodeQuery, optionQuery, headerWithFilter, similarityByExcelRow]);

  const qtyEqual = (a: unknown, b: unknown) => {
    const na =
      a === null || a === undefined || a === "" ? null : Number(a);
    const nb =
      b === null || b === undefined || b === "" ? null : Number(b);
    if (na === null && nb === null) return true;
    if (na === null || nb === null) return false;
    return Number.isFinite(na) && Number.isFinite(nb) && na === nb;
  };

  const onGridChange = useCallback(
    (next: DeskRow[], operations: Array<{ type: string; fromRowIndex?: number; toRowIndex?: number }>) => {
      if (!sheet) return;
      const prevById = new Map(filteredRows.map((r) => [r.row_id, r]));
      const editedIds = new Set<string>();
      const confirmedSameIds = new Set<string>();
      const changedCells = new Map<string, Record<string, unknown>>();
      for (const op of operations) {
        if (op.type !== "UPDATE") continue;
        const from = op.fromRowIndex ?? 0;
        // toRowIndex는 마지막 줄 다음 번호다. 포함하면 바로 아래 줄까지 검수 완료된다.
        const to = op.toRowIndex ?? from + 1;
        for (let i = from; i < to; i += 1) {
          const row = next[i];
          const before = prevById.get(String(row?.row_id));
          if (!row || !before) continue;
          let touched = false;
          let valueChanged = false;
          for (const col of sheet.columns) {
            const editable = col.key === "received_qty" ? true : col.editable;
            if (!editable) continue;
            const a = before[col.key];
            const b = row[col.key];
            const changed = QTY_KEYS.has(col.key)
              ? !qtyEqual(a, b)
              : String(a ?? "") !== String(b ?? "");
            if (changed) {
              touched = true;
              valueChanged = true;
              editedIds.add(String(row.row_id));
              changedCells.set(String(row.row_id), {
                ...changedCells.get(String(row.row_id)),
                [col.key]: b,
              });
              schedulePatch(
                String(row.row_id),
                col.key,
                QTY_KEYS.has(col.key) && (b === null || b === undefined || b === "")
                  ? 0
                  : b ?? null,
              );
            }
          }
          // Re-commit same value (e.g. 발주수량 0 again) still counts as 검수 확인.
          if (!valueChanged && rowNeedsDeskReview(before)) {
            for (const col of sheet.columns) {
              const editable = col.key === "received_qty" ? true : col.editable;
              if (!editable) continue;
              // Datasheet may emit UPDATE on Enter even when unchanged.
              touched = true;
              confirmedSameIds.add(String(row.row_id));
              const field = reviewHighlightKeys(before).has(col.key)
                ? col.key
                : "order_qty";
              const raw = before[field];
              schedulePatch(
                String(row.row_id),
                field,
                QTY_KEYS.has(field) && (raw === null || raw === undefined || raw === "")
                  ? 0
                  : (raw ?? 0),
              );
              break;
            }
          }
          if (touched) editedIds.add(String(row.row_id));
        }
      }
      setSheet((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          rows: prev.rows.map((r) => {
            // 표가 들고 있던 옛날 행으로 다른 입력을 덮지 않도록, 바뀐 칸만 반영한다.
            if (!editedIds.has(String(r.row_id)) && !confirmedSameIds.has(String(r.row_id))) {
              return r;
            }
            const updated: DeskRow = { ...r, ...changedCells.get(String(r.row_id)) };
            const status = String(updated.desk_status || "");
            const nextStatus =
              status === "검수 필요" ||
              status === "발주" ||
              status === "발주 옵션 연결" ||
              !status
                ? "검수 완료"
                : status;
            return {
              ...updated,
              desk_status: nextStatus,
              desk_reviewed: true,
            };
          }),
        };
      });
    },
    [sheet, filteredRows, schedulePatch],
  );

  const addRow = async () => {
    if (!orderId) return;
    const supplier = selectedSuppliers[0] || sheet?.suppliers[0] || "";
    const barcode = window.prompt("새 행 바코드번호 (필수, 자동생성 없음)");
    if (!barcode?.trim()) return;
    const product = window.prompt("사입상품명", "") ?? "";
    const option = window.prompt("옵션내용", "") ?? "";
    const qtyText = window.prompt("발주수량", "1") ?? "1";
    setSaveState("saving");
    try {
      const response = await fetch(`${apiBase}/api/orders/${orderId}/worksheet/rows`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          values: {
            barcode: barcode.trim(),
            supplier,
            product_name: product.trim() || "새상품",
            option: option.trim() || null,
            order_qty: Number(qtyText) || 0,
            option_grade: "일반등급",
          },
        }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = (await response.json()) as Worksheet;
      applyServerSheet(data);
      setSaveState("saved");
    } catch (err) {
      setSaveState("error");
      setError(err instanceof Error ? err.message : "행 추가 실패");
    }
  };

  const duplicateRow = async () => {
    if (!orderId || !selectedRowId) return;
    setSaveState("saving");
    try {
      const response = await fetch(`${apiBase}/api/orders/${orderId}/worksheet/rows`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ duplicate_from: selectedRowId, values: {} }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = (await response.json()) as Worksheet;
      applyServerSheet(data);
      setSaveState("saved");
    } catch (err) {
      setSaveState("error");
      setError(err instanceof Error ? err.message : "복제 실패");
    }
  };

  const cancelRow = async () => {
    if (!orderId || !selectedRowId) return;
    if (!window.confirm("선택한 발주 행을 취소 처리할까요? (이력 보존, 원본 엑셀 미변경)")) return;
    setSaveState("saving");
    try {
      const response = await fetch(
        `${apiBase}/api/orders/${orderId}/worksheet/rows/${encodeURIComponent(selectedRowId)}/cancel`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: "cancelled", reason: "desk_cancel" }),
        },
      );
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = (await response.json()) as Worksheet;
      applyServerSheet(data);
      setSelectedRowId(null);
      setSaveState("saved");
    } catch (err) {
      setSaveState("error");
      setError(err instanceof Error ? err.message : "취소 실패");
    }
  };

  const undo = async () => {
    if (!orderId) return;
    if (!(await flushPendingNow())) return;
    const response = await fetch(`${apiBase}/api/orders/${orderId}/worksheet/undo`, {
      method: "POST",
    });
    if (!response.ok) {
      setError(await responseMessage(response));
      return;
    }
    const data = (await response.json()) as Worksheet;
    applyServerSheet(data);
    setSaveState("saved");
  };

  const loadCandidates = async () => {
    if (!orderId || !selectedRow) return;
    setCandidateBusy(true);
    setError("");
    try {
      const response = await fetch(`${apiBase}/api/orders/option-suggestions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          order_id: orderId,
          supplier: selectedRow.supplier,
          product_name: selectedRow.product_name,
          color: String(selectedRow.option || "").split("/")[0] || null,
          size: String(selectedRow.option || "").split("/")[1] || null,
          browse_all: true,
          limit: 30,
        }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = await response.json();
      setCandidates((data.candidates || []) as OptionCandidate[]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "후보 조회 실패");
    } finally {
      setCandidateBusy(false);
    }
  };

  const currentUnregSupplier =
    selectedSuppliers.length === 1
      ? selectedSuppliers[0]
      : String(selectedUnregistered?.supplier || selectedSuppliers[0] || "");

  const loadUnregCandidates = async () => {
    if (!orderId || !selectedUnregistered) {
      setError("발주 미등록 상품을 먼저 선택하세요.");
      return;
    }
    setUnregBusy(true);
    setError("");
    try {
      const response = await fetch(`${apiBase}/api/orders/option-suggestions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          order_id: orderId,
          supplier: currentUnregSupplier || selectedUnregistered.supplier || null,
          product_name:
            unregSearch.trim() || selectedUnregistered.product_name || null,
          color: selectedUnregistered.color || null,
          size: selectedUnregistered.size || null,
          search: unregSearch.trim() || undefined,
          browse_all: true,
          supplier_scope: unregScope,
          any_supplier: unregScope !== "current",
          limit: 40,
        }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = await response.json();
      setUnregCandidates((data.candidates || []) as OptionCandidate[]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "발주 후보 검색 실패");
    } finally {
      setUnregBusy(false);
    }
  };

  const cloneCandidateForUnregistered = async (candidate: OptionCandidate) => {
    if (!orderId || !selectedUnregistered) return;
    const targetSupplier =
      currentUnregSupplier || String(selectedUnregistered.supplier || "").trim();
    if (!targetSupplier) {
      setError("복제할 거래처를 선택하세요.");
      return;
    }
    const source = (sheet?.rows || []).find(
      (r) => Number(r.excel_row) === Number(candidate.excel_row),
    );
    if (!source?.row_id) {
      setError("복제할 발주 행을 찾지 못했습니다.");
      return;
    }
    setUnregBusy(true);
    setSaveState("saving");
    try {
      const optionParts = [
        selectedUnregistered.color || "",
        selectedUnregistered.size || "",
      ]
        .filter(Boolean)
        .join("/");
      const response = await fetch(`${apiBase}/api/orders/${orderId}/worksheet/rows`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          duplicate_from: source.row_id,
          values: {
            supplier: targetSupplier,
            product_name:
              selectedUnregistered.product_name || source.product_name || "새상품",
            option: optionParts || source.option || null,
            order_qty:
              typeof selectedUnregistered.quantity === "number"
                ? selectedUnregistered.quantity
                : source.order_qty ?? 1,
          },
        }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = (await response.json()) as Worksheet;
      applyServerSheet(data);
      const added = [...(data.rows || [])]
        .filter((r) => r.origin === "added")
        .sort((a, b) => Number(a.excel_row) - Number(b.excel_row))[0];
      if (added?.row_id) setSelectedRowId(String(added.row_id));
      setSaveState("saved");
    } catch (err) {
      setSaveState("error");
      setError(err instanceof Error ? err.message : "복제 실패");
    } finally {
      setUnregBusy(false);
    }
  };

  const addRowForUnregistered = async () => {
    if (!orderId || !selectedUnregistered) return;
    const supplier =
      currentUnregSupplier || String(selectedUnregistered.supplier || "").trim();
    if (!supplier) {
      setError("신규 행 거래처를 선택하세요.");
      return;
    }
    const barcode = window.prompt("새 행 바코드번호 (필수, 자동생성 없음)");
    if (!barcode?.trim()) return;
    const optionParts = [
      selectedUnregistered.color || "",
      selectedUnregistered.size || "",
    ]
      .filter(Boolean)
      .join("/");
    setUnregBusy(true);
    setSaveState("saving");
    try {
      const response = await fetch(`${apiBase}/api/orders/${orderId}/worksheet/rows`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          values: {
            barcode: barcode.trim(),
            supplier,
            product_name: selectedUnregistered.product_name || "새상품",
            option: optionParts || null,
            order_qty:
              typeof selectedUnregistered.quantity === "number"
                ? selectedUnregistered.quantity
                : 1,
            option_grade: "일반등급",
          },
        }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = (await response.json()) as Worksheet;
      applyServerSheet(data);
      const added = [...(data.rows || [])]
        .filter((r) => r.origin === "added")
        .sort((a, b) => Number(a.excel_row) - Number(b.excel_row))[0];
      if (added?.row_id) setSelectedRowId(String(added.row_id));
      setSaveState("saved");
    } catch (err) {
      setSaveState("error");
      setError(err instanceof Error ? err.message : "행 추가 실패");
    } finally {
      setUnregBusy(false);
    }
  };

  const linkUnregisteredToSelected = async () => {
    if (!selectedUnregistered) {
      setError("발주 미등록 상품을 선택하세요.");
      return;
    }
    if (selectedRow?.excel_row == null || !Number.isFinite(Number(selectedRow.excel_row))) {
      setError("연결할 발주 행을 먼저 선택하세요. (복제/신규 후 연결)");
      return;
    }
    setOcrDetail({
      match_id: selectedUnregistered.match_id,
      document_id: selectedUnregistered.document_id,
      row_id: selectedUnregistered.row_id,
      filename: selectedUnregistered.filename,
      product_name: selectedUnregistered.product_name,
      color: selectedUnregistered.color,
      size: selectedUnregistered.size,
      quantity: selectedUnregistered.quantity,
      combined_text: selectedUnregistered.combined_text,
      status: selectedUnregistered.status,
    });
    await linkOcrToOrder(Number(selectedRow.excel_row), {
      match_id: selectedUnregistered.match_id,
      document_id: selectedUnregistered.document_id,
      row_id: selectedUnregistered.row_id,
      filename: selectedUnregistered.filename,
      product_name: selectedUnregistered.product_name,
      color: selectedUnregistered.color,
      size: selectedUnregistered.size,
      quantity: selectedUnregistered.quantity,
      combined_text: selectedUnregistered.combined_text,
      status: selectedUnregistered.status,
    });
    setUnregSelectedKey(null);
    setUnregCandidates([]);
  };

  const markUnregisteredNonOrder = async () => {
    if (!orderId || !selectedUnregistered?.document_id || !selectedUnregistered?.row_id) {
      setError("비대상 분류할 발주 미등록 상품을 선택하세요.");
      return;
    }
    const reason =
      window.prompt("발주 비대상 사유", "주문 비대상")?.trim() || "주문 비대상";
    setUnregBusy(true);
    setError("");
    try {
      if (matchRunId && selectedUnregistered.match_id) {
        const matchRes = await fetch(
          `${apiBase}/api/orders/match/${matchRunId}/items/${encodeURIComponent(
            selectedUnregistered.match_id,
          )}`,
          {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              disposition: "non_order",
              disposition_reason: reason,
            }),
          },
        );
        if (!matchRes.ok) throw new Error(await responseMessage(matchRes));
      }
      const response = await fetch(
        `${apiBase}/api/orders/${orderId}/worksheet/exclude-ocr`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            document_id: selectedUnregistered.document_id,
            row_id: selectedUnregistered.row_id,
            match_id: selectedUnregistered.match_id || null,
            reason,
            enrich: true,
          }),
        },
      );
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = (await response.json()) as Worksheet;
      applyServerSheet(data);
      setUnregSelectedKey(null);
      setUnregCandidates([]);
      setSaveState("saved");
    } catch (err) {
      setError(err instanceof Error ? err.message : "비대상 분류 실패");
    } finally {
      setUnregBusy(false);
    }
  };

  const resolveMatchId = async (target: OcrLink): Promise<string | null> => {
    if (target.match_id) return String(target.match_id);
    if (!matchRunId || !target.document_id || !target.row_id) return null;
    const response = await fetch(`${apiBase}/api/orders/match/${matchRunId}`);
    if (!response.ok) return null;
    const data = await response.json();
    const found = ((data.matches || []) as Array<Record<string, unknown>>).find((item) => {
      const ocr = (item.ocr_product || {}) as Record<string, unknown>;
      return (
        String(ocr.document_id || "") === String(target.document_id) &&
        String(ocr.row_id || "") === String(target.row_id)
      );
    });
    return found?.match_id ? String(found.match_id) : null;
  };

  const linkOcrToOrder = async (excelRow: number, link?: OcrLink | null) => {
    const target = link || ocrDetail;
    if (!matchRunId || !target?.document_id || !target?.row_id) {
      setError("연결하려면 파이프라인 매칭과 OCR 선택이 필요합니다.");
      return;
    }
    setLinkBusy(true);
    try {
      const matchId = await resolveMatchId(target);
      if (!matchId) {
        const response = await fetch(
          `${apiBase}/api/ocr/reviews/${target.document_id}/rows/${encodeURIComponent(String(target.row_id))}`,
          {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              fields: {
                product_name: target.product_name || null,
                color: target.color || null,
                size: target.size || null,
                quantity: target.quantity ?? null,
              },
              confirm: true,
              dpi: 200,
              source: "rendered",
              page_number: pageNumber,
              order_excel_row: excelRow,
              pipeline_id: pipelineId || undefined,
            }),
          },
        );
        if (!response.ok) throw new Error(await responseMessage(response));
      } else {
        const response = await fetch(
          `${apiBase}/api/orders/match/${matchRunId}/items/${encodeURIComponent(matchId)}`,
          {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              order_excel_row: excelRow,
              ocr_document_id: target.document_id,
              ocr_row_id: target.row_id,
            }),
          },
        );
        if (!response.ok) throw new Error(await responseMessage(response));
      }
      if (pipelineId) {
        await fetch(`${apiBase}/api/receiving/pipelines/${pipelineId}/refresh`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ rematch: false, reapply_receiving: true }),
        });
      }
      await loadSheet();
    } catch (err) {
      setError(err instanceof Error ? err.message : "연결 실패");
    } finally {
      setLinkBusy(false);
    }
  };

  const linkSelectedPdfOcr = async () => {
    if (selectedRow?.excel_row == null || !Number.isFinite(Number(selectedRow.excel_row))) {
      setError("연결할 발주 행을 먼저 선택하세요.");
      return;
    }
    if (!ocrDetail?.document_id || !ocrDetail?.row_id) {
      setError("PDF OCR 행을 선택하세요.");
      return;
    }
    await linkOcrToOrder(Number(selectedRow.excel_row), ocrDetail);
  };

  const clearLink = async () => {
    if (!matchRunId || !ocrDetail?.match_id) return;
    setLinkBusy(true);
    try {
      const response = await fetch(
        `${apiBase}/api/orders/match/${matchRunId}/items/${ocrDetail.match_id}`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ clear: true }),
        },
      );
      if (!response.ok) throw new Error(await responseMessage(response));
      if (pipelineId) {
        await fetch(`${apiBase}/api/receiving/pipelines/${pipelineId}/refresh`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ rematch: false, reapply_receiving: true }),
        });
      }
      await loadSheet();
    } catch (err) {
      setError(err instanceof Error ? err.message : "연결 해제 실패");
    } finally {
      setLinkBusy(false);
    }
  };

  const saveOcrFields = async (confirm = false) => {
    if (!ocrDetail?.document_id || !ocrDetail?.row_id) {
      setError("수정할 OCR 행이 없습니다.");
      return;
    }
    setOcrEditBusy(true);
    setError("");
    try {
      const qtyRaw = ocrDraft.quantity.trim();
      const quantity =
        qtyRaw === "" ? null : Number.isFinite(Number(qtyRaw)) ? Number(qtyRaw) : qtyRaw;
      const response = await fetch(
        `${apiBase}/api/ocr/reviews/${ocrDetail.document_id}/rows/${encodeURIComponent(ocrDetail.row_id)}`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            fields: {
              product_name: ocrDraft.product_name.trim() || null,
              color: ocrDraft.color.trim() || null,
              size: ocrDraft.size.trim() || null,
              quantity,
            },
            confirm,
            dpi: 200,
            source: "rendered",
            page_number: pageNumber,
            order_excel_row:
              confirm &&
              selectedRow?.excel_row != null &&
              Number.isFinite(Number(selectedRow.excel_row))
                ? Number(selectedRow.excel_row)
                : undefined,
            pipeline_id: pipelineId || undefined,
          }),
        },
      );
      if (!response.ok) throw new Error(await responseMessage(response));
      if (pipelineId) {
        await fetch(`${apiBase}/api/receiving/pipelines/${pipelineId}/refresh`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ rematch: !confirm, reapply_receiving: true }),
        });
      }
      setOcrDetail((prev) =>
        prev
          ? {
              ...prev,
              product_name: ocrDraft.product_name,
              color: ocrDraft.color,
              size: ocrDraft.size,
              quantity: typeof quantity === "number" ? quantity : prev.quantity,
            }
          : prev,
      );
      await loadSheet();
    } catch (err) {
      setError(err instanceof Error ? err.message : "OCR 저장 실패");
    } finally {
      setOcrEditBusy(false);
    }
  };

  const runExport = async () => {
    if (!pipelineId) {
      setError("내보낼 파이프라인이 없습니다. 먼저 입고 작업대에서 자동 입고를 실행하세요.");
      return;
    }
    setExportBusy(true);
    try {
      if (!(await flushPendingNowRef.current())) {
        throw new Error("저장되지 않은 입력이 있습니다. 저장된 뒤 다시 시도하세요.");
      }
      const refresh = await fetch(
        `${apiBase}/api/receiving/pipelines/${pipelineId}/refresh?rematch=false`,
        { method: "POST" },
      );
      if (!refresh.ok) throw new Error(await responseMessage(refresh));
      const refreshed = (await refresh.json()) as {
        pipeline?: { receiving_run_id?: string; export_id?: string };
        receiving_run_id?: string;
        export_id?: string;
      };
      const pipe = refreshed.pipeline || refreshed;
      const receivingRunId = String(pipe.receiving_run_id || "");
      if (!receivingRunId) throw new Error("입고 실행 ID가 없습니다.");
      const response = await fetch(`${apiBase}/api/receiving/export`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ receiving_run_id: receivingRunId }),
      });
      if (!response.ok) throw new Error(await responseMessage(response));
      const data = await response.json();
      const id = String(data.export_id || data.export?.export_id || pipe.export_id || "");
      const total = data.summary?.desk_received_qty_total ?? data.complete_workbook?.received_qty_total;
      if (typeof total === "number") {
        setDeskReceivedTotal(total);
      } else {
        const fallback = (sheet?.rows || []).reduce((sum, row) => {
          if (row.row_status && row.row_status !== "active") return sum;
          const qty = Number(row.received_qty);
          return sum + (Number.isFinite(qty) ? qty : 0);
        }, 0);
        setDeskReceivedTotal(fallback);
      }
      setLocalExportId(id);
      onExportReady?.(id);
      await loadSheet();
    } catch (err) {
      setError(err instanceof Error ? err.message : "내보내기 실패");
    } finally {
      setExportBusy(false);
    }
  };

  const onRailResizeStart = (event: ReactMouseEvent) => {
    if (event.button !== 0) return;
    event.preventDefault();
    railDragRef.current = { startX: event.clientX, startW: pdfRailWidth };
    const onMove = (e: MouseEvent) => {
      if (!railDragRef.current) return;
      const next = railDragRef.current.startW + (e.clientX - railDragRef.current.startX);
      setPdfRailWidth(Math.max(240, Math.min(560, next)));
    };
    const onUp = () => {
      railDragRef.current = null;
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const onSlicerWidthResizeStart = (event: ReactMouseEvent) => {
    if (event.button !== 0) return;
    event.preventDefault();
    slicerWidthDragRef.current = { startX: event.clientX, startW: slicerPaneWidth };
    const onMove = (e: MouseEvent) => {
      if (!slicerWidthDragRef.current) return;
      const next =
        slicerWidthDragRef.current.startW - (e.clientX - slicerWidthDragRef.current.startX);
      setSlicerPaneWidth(Math.max(180, Math.min(360, next)));
    };
    const onUp = () => {
      slicerWidthDragRef.current = null;
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const onSlicerHeightResizeStart = (event: ReactMouseEvent) => {
    if (event.button !== 0) return;
    event.preventDefault();
    const supplierPane = slicersPaneRef.current?.querySelector<HTMLElement>(".is-supplier");
    slicerHeightDragRef.current = {
      startY: event.clientY,
      startH: supplierPane?.offsetHeight ?? 610,
    };
    const onMove = (e: MouseEvent) => {
      if (!slicerHeightDragRef.current) return;
      const paneH = slicersPaneRef.current?.clientHeight ?? 520;
      const next =
        slicerHeightDragRef.current.startH + (e.clientY - slicerHeightDragRef.current.startY);
      const maxH = Math.max(160, paneH - 126);
      setManualSlicer({ orderId, height: Math.max(120, Math.min(maxH, next)) });
    };
    const onUp = () => {
      slicerHeightDragRef.current = null;
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const toggleFullscreen = async () => {
    const root = deskRootRef.current;
    if (!root) return;
    try {
      if (!document.fullscreenElement) await root.requestFullscreen();
      else await document.exitFullscreen();
    } catch {
      setError("전체 화면을 사용할 수 없습니다.");
    }
  };

  const pdfPageCount =
    documents.find((d) => d.id === pdfDocId)?.page_count ||
    documents.find((d) => d.filename === ocrDetail?.filename)?.page_count ||
    1;
  const pdfFilename = documents.find((d) => d.id === pdfDocId)?.filename || "";
  const imageUrl = pdfDocId
    ? `${apiBase}/api/pdfs/${pdfDocId}/pages/${pageNumber}/rendered?dpi=200`
    : null;

  const selectedSupplierSummary =
    selectedSuppliers.length === 0
      ? "전체 거래처"
      : selectedSuppliers.length === 1
        ? selectedSuppliers[0]
        : `${selectedSuppliers.length}개 거래처`;

  if (!orderId) {
    return (
      <div className={`order-desk ${embedded ? "is-embedded" : ""}`}>
        <div className="order-desk-empty">
          발주 엑셀과 장끼를 올리면 이 자리에서 바로 매칭·수정할 수 있습니다.
        </div>
      </div>
    );
  }

  return (
    <div
      className={`order-desk is-excel ${embedded ? "is-embedded" : "is-focus"}`}
      ref={deskRootRef}
    >
      {embedded ? (
        <div className="order-desk-embedded-meta">
          <strong>발주 작업대</strong>
          {kpiFilter ? (
            <span className="order-desk-kpi-chip">
              필터: {DESK_KPI_FILTER_LABEL[kpiFilter]} ({filteredRows.length})
              <button
                type="button"
                aria-label="KPI 필터 해제"
                onClick={() => onKpiFilterClear?.()}
              >
                ✕
              </button>
            </span>
          ) : null}
          <span>{orderFilename || sheet?.filename || orderId}</span>
          <span className={`order-desk-save is-${saveState}`}>
            {saveState === "saving"
              ? "저장 중…"
              : saveState === "saved"
                ? "저장됨"
                : saveState === "error"
                  ? "저장 실패"
                  : "수정 대기"}
          </span>
          <span className="order-desk-stats">
            {selectedSupplierSummary} · 표시 {filteredRows.length}
            {sheet?.stats ? ` · OCR연결 ${sheet.stats.linked}` : ""}
          </span>
          <button
            type="button"
            className={`order-desk-misong-btn ${misongConfirmSuppliers.length ? "is-warn" : ""}`}
            onClick={() => {
              setMisongCopyState("idle");
              setMisongPopupOpen(true);
            }}
          >
            미송확인 거래처
            {misongConfirmSuppliers.length ? ` (${misongConfirmSuppliers.length})` : ""}
          </button>
          {error ? <div className="order-desk-error">{error}</div> : null}
        </div>
      ) : (
        <header className="order-desk-toolbar is-compact">
          <div className="order-desk-title">
            <strong>발주 작업대</strong>
            {kpiFilter ? (
              <span className="order-desk-kpi-chip">
                필터: {DESK_KPI_FILTER_LABEL[kpiFilter]} ({filteredRows.length})
                <button
                  type="button"
                  aria-label="KPI 필터 해제"
                  onClick={() => onKpiFilterClear?.()}
                >
                  ✕
                </button>
              </span>
            ) : null}
            <span>{orderFilename || sheet?.filename || orderId}</span>
            <span className={`order-desk-save is-${saveState}`}>
              {saveState === "saving"
                ? "저장 중…"
                : saveState === "saved"
                  ? "저장됨"
                  : saveState === "error"
                    ? "저장 실패"
                    : "수정 대기"}
            </span>
            <span className="order-desk-stats">
              {selectedSupplierSummary} · 표시 {filteredRows.length}
              {sheet?.stats ? ` · OCR연결 ${sheet.stats.linked}` : ""}
            </span>
          </div>
          <div className="order-desk-filters">
            <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="전체 검색" />
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              aria-label="상태 필터"
            >
              <option value="">상태 전체</option>
              <option value="review">검수 필요</option>
              <option value="reviewed">검수 완료</option>
              <option value="linked">OCR 연결</option>
              <option value="received">정상 입고</option>
              <option value="misong">미송</option>
              <option value="cancelled">취소 행</option>
              <option value="all">취소 포함</option>
            </select>
            <button type="button" onClick={() => void loadSheet()}>
              새로고침
            </button>
            <button type="button" onClick={() => void addRow()}>
              + 행
            </button>
            <button type="button" disabled={!selectedRowId} onClick={() => void duplicateRow()}>
              복제
            </button>
            <button type="button" disabled={!selectedRowId} onClick={() => void cancelRow()}>
              취소
            </button>
            <button type="button" disabled={!sheet?.can_undo} onClick={() => void undo()}>
              실행취소
            </button>
            <button type="button" onClick={() => setShowExtraCols((v) => !v)}>
              {showExtraCols ? "핵심열" : "전체열"}
            </button>
            <button type="button" onClick={() => setPdfCollapsed((v) => !v)}>
              {pdfCollapsed ? "PDF 펼치기" : "PDF 접기"}
            </button>
            <button type="button" onClick={() => void toggleFullscreen()}>
              전체화면
            </button>
            <button type="button" disabled={exportBusy} onClick={() => void runExport()}>
              {exportBusy ? "내보내는 중…" : "내보내기"}
            </button>
            <button
              type="button"
              className={misongConfirmSuppliers.length ? "is-warn" : undefined}
              onClick={() => {
                setMisongCopyState("idle");
                setMisongPopupOpen(true);
              }}
            >
              미송확인 거래처
              {misongConfirmSuppliers.length ? ` (${misongConfirmSuppliers.length})` : ""}
            </button>
            {localExportId ? (
              <span className="order-desk-exports">
                <a href={exportDownloadUrl(apiBase, localExportId, "receiving_csv")}>
                  {`입고엑셀${exportDateStamp()}`}
                </a>
                <a href={exportDownloadUrl(apiBase, localExportId, "complete_xlsx")}>
                  {`완료엑셀${exportDateStamp()}`}
                </a>
                {deskReceivedTotal != null ? (
                  <span>{`[총 입고수량 : ${deskReceivedTotal}개]`}</span>
                ) : null}
              </span>
            ) : null}
          </div>
          {error ? <div className="order-desk-error">{error}</div> : null}
        </header>
      )}

      <div className="order-desk-work">
        <div className="order-desk-main-row">
          {!pdfCollapsed ? (
            <section
              className="order-desk-janggi is-rail"
              style={{ width: pdfRailWidth, flexBasis: pdfRailWidth }}
              aria-label="장끼 PDF"
            >
              <header className="order-desk-janggi-rail-head">
                <strong>장끼</strong>
                <select
                  value={pdfDocId}
                  onChange={(e) => {
                    supplierPdfLock.current = true;
                    supplierPdfLockName.current = String(selectedRow?.supplier || selectedSuppliers[0] || "");
                    setPdfDocId(e.target.value);
                    setPageNumber(1);
                    if (e.target.value) {
                      void fetch(`${apiBase}/api/pdfs/${e.target.value}/render?dpi=200`, {
                        method: "POST",
                      }).catch(() => undefined);
                    }
                  }}
                  aria-label="장끼 PDF 선택"
                >
                  <option value="">PDF</option>
                  {(pdfChoicesForSelection.length ? pdfChoicesForSelection : documents).map(
                    (d) => (
                      <option key={d.id} value={d.id}>
                        {d.filename}
                      </option>
                    ),
                  )}
                </select>
                {missingPdfSuppliers.length ? (
                  <span className="order-desk-pdf-missing">
                    미등록 {missingPdfSuppliers.length}
                  </span>
                ) : null}
                <button
                  type="button"
                  disabled={pageNumber <= 1}
                  onClick={() => setPageNumber((p) => Math.max(1, p - 1))}
                >
                  ◀
                </button>
                <span>
                  {pageNumber}/{pdfPageCount}
                </span>
                <button
                  type="button"
                  disabled={pageNumber >= pdfPageCount}
                  onClick={() => setPageNumber((p) => Math.min(pdfPageCount, p + 1))}
                >
                  ▶
                </button>
                <button type="button" onClick={() => setZoom((z) => Math.max(60, z - 10))}>
                  −
                </button>
                <span>{zoom}%</span>
                <button type="button" onClick={() => setZoom((z) => Math.min(220, z + 10))}>
                  +
                </button>
                <button type="button" onClick={() => setZoom(100)}>
                  맞춤
                </button>
              </header>
              <div className="order-desk-janggi-body">
                <div className="order-desk-janggi-stage">
                  {imageUrl ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      src={imageUrl}
                      alt={pdfFilename || "장끼 PDF"}
                      className="order-desk-janggi-img"
                      style={{ transform: `translateX(-50%) scale(${zoom / 100})` }}
                    />
                  ) : (
                    <div className="order-desk-empty">
                      {selectedSuppliers.length === 0
                        ? "오른쪽 거래처명 필터로 거래처를 선택하면 장끼가 표시됩니다."
                        : missingPdfSuppliers.length === selectedSuppliers.length
                          ? `PDF 미등록: ${missingPdfSuppliers.join(", ")}`
                          : "선택한 거래처의 장끼 PDF를 고르세요."}
                    </div>
                  )}
                </div>
              </div>
              <div
                className="order-desk-splitter is-rail"
                onMouseDown={onRailResizeStart}
                role="separator"
                aria-orientation="vertical"
                aria-label="장끼 너비 조절"
              />
            </section>
          ) : null}

          <div className="order-desk-grid-wrap" ref={filterPanelRef}>
            {openFilter ? (
              <div className={`order-desk-filter-pop is-${openFilter}`}>
                {openFilter === "barcode" ? (
                  <>
                    <div className="order-desk-filter-pop-head">
                      <strong>바코드/상품코드 필터</strong>
                    </div>
                    <input
                      value={barcodeQuery}
                      onChange={(e) => setBarcodeQuery(e.target.value)}
                      placeholder="바코드·코드 검색"
                      autoFocus
                    />
                    <button type="button" onClick={() => setBarcodeQuery("")}>
                      지우기
                    </button>
                  </>
                ) : null}
                {openFilter === "option" ? (
                  <>
                    <div className="order-desk-filter-pop-head">
                      <strong>옵션내용 필터</strong>
                    </div>
                    <input
                      value={optionQuery}
                      onChange={(e) => setOptionQuery(e.target.value)}
                      placeholder="옵션 검색"
                      autoFocus
                    />
                    <button type="button" onClick={() => setOptionQuery("")}>
                      지우기
                    </button>
                  </>
                ) : null}
              </div>
            ) : null}

            {misongConfirmSuppliers.length ? (
              <section className="order-desk-misong-strip" aria-label="미송확인 거래처">
                <header>
                  <strong>미송확인 거래처</strong>
                  <span>발주수량 있음 · 장끼 없음 · 발주자와 구두거래 확인</span>
                  <em>{misongConfirmSuppliers.length}</em>
                  <button
                    type="button"
                    onClick={() => {
                      setMisongCopyState("idle");
                      setMisongPopupOpen(true);
                    }}
                  >
                    목록 보기·복사
                  </button>
                </header>
              </section>
            ) : null}

            {exchangeProcessRows.length ? (
              <section className="order-desk-defect" aria-label="교환 처리 목록">
                <header>
                  <strong>교환 처리</strong>
                  <span>장끼 음수·교환차감 · 셀메이트 교환협의서 처리</span>
                  <em>{exchangeProcessRows.length}</em>
                </header>
                <ul>
                  {exchangeProcessRows.map((item) => (
                    <li key={String(item.row_id || `${item.supplier}-${item.product_name}-${item.option}`)}>
                      <button
                        type="button"
                        onClick={() => {
                          const row = sheet?.rows.find((r) => r.row_id === item.row_id);
                          if (row) focusDeskRow(row);
                        }}
                      >
                        <span className="order-desk-defect-tag">교환 처리</span>
                        <strong>{item.supplier || "-"}</strong>
                        <span>{item.product_name || "-"}</span>
                        <span>{item.option || "-"}</span>
                        <em>교환 {item.exchange_qty ?? 0}</em>
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}

            {defectExchangeRows.length ? (
              <section className="order-desk-defect" aria-label="불량교환 목록">
                <header>
                  <strong>불량교환</strong>
                  <span>입고가 발주+미송보다 많음 · 셀메이트 교환탭에서 처리</span>
                  <em>{defectExchangeRows.length}</em>
                </header>
                <ul>
                  {defectExchangeRows.map((item) => (
                    <li key={String(item.row_id || `${item.supplier}-${item.product_name}-${item.option}`)}>
                      <button
                        type="button"
                        onClick={() => {
                          const row = sheet?.rows.find((r) => r.row_id === item.row_id);
                          if (row) focusDeskRow(row);
                        }}
                      >
                        <span className="order-desk-defect-tag">불량교환</span>
                        <strong>{item.supplier || "-"}</strong>
                        <span>{item.product_name || "-"}</span>
                        <span>{item.option || "-"}</span>
                        <em>불량 {item.defect_qty ?? item.received_qty ?? 0}</em>
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}

            {misongPopupOpen ? (
              <div
                className="order-desk-modal-backdrop"
                role="presentation"
                onClick={() => setMisongPopupOpen(false)}
              >
                <div
                  className="order-desk-modal"
                  role="dialog"
                  aria-modal="true"
                  aria-labelledby="misong-confirm-title"
                  onClick={(event) => event.stopPropagation()}
                >
                  <header>
                    <div>
                      <h2 id="misong-confirm-title">미송확인 거래처</h2>
                      <p>
                        구두거래 확인된 거래처만 체크하세요. 체크된 거래처는 발주수량을 유지하고,
                        미체크는 발주수량 0 후 misong 엑셀(최종미송≥1)을 내려받습니다.
                      </p>
                    </div>
                    <button type="button" onClick={() => setMisongPopupOpen(false)}>
                      닫기
                    </button>
                  </header>
                  {misongConfirmSuppliers.length === 0 ? (
                    <div className="order-desk-modal-empty">해당 거래처가 없습니다.</div>
                  ) : (
                    <ul className="order-desk-modal-checklist">
                      {misongConfirmSuppliers.map((name) => (
                        <li key={name}>
                          <label>
                            <input
                              type="checkbox"
                              checked={checkedMisongSuppliers.has(name)}
                              onChange={() => toggleMisongSupplier(name)}
                            />
                            <span>{name}</span>
                          </label>
                        </li>
                      ))}
                    </ul>
                  )}
                  <footer>
                    <button
                      type="button"
                      className="order-desk-modal-secondary-btn"
                      disabled={!misongConfirmSuppliers.length}
                      onClick={() => void copyMisongConfirm()}
                    >
                      {misongCopyState === "copied"
                        ? "복사됨"
                        : misongCopyState === "error"
                          ? "복사 실패"
                          : "목록 복사"}
                    </button>
                    <button
                      type="button"
                      className="order-desk-modal-copy-btn"
                      disabled={!orderId || misongDownloadBusy}
                      onClick={() => void downloadMisongCsv()}
                    >
                      {misongDownloadBusy
                        ? "생성 중…"
                        : `misong${exportDateStamp()}.csv`}
                    </button>
                  </footer>
                </div>
              </div>
            ) : null}

            <div
              className="order-desk-grid"
              onInput={(event) => {
                // 0 위에 다시 0을 치면 React onChange가 생략된다. input 이벤트로 같은 값 확정을 감지.
                if (!activeCell || !(event.target instanceof HTMLInputElement)) return;
                if (gridColumns[activeCell.col]?.id !== "received_qty") return;
                const row = filteredRowsRef.current[activeCell.row];
                const text = event.target.value.trim();
                if (!row || text === "" || !rowNeedsDeskReview(row)) return;
                if (!qtyEqual(text, row.received_qty)) return;
                markRowReviewed(row, { field: "received_qty", value: Number(text) });
              }}
              onKeyDownCapture={(event) => {
                // Re-enter same value (esp. 0) often skips onChange — Enter still confirms 검수.
                if (event.key !== "Enter" || event.shiftKey || event.ctrlKey || event.metaKey) {
                  return;
                }
                const row =
                  (activeCell
                    ? filteredRowsRef.current[activeCell.row] || filteredRows[activeCell.row]
                    : null) || selectedRow;
                if (!row || !rowNeedsDeskReview(row)) return;
                const rowId = String(row.row_id);
                // onChange(값 확정) 이후에 돌리기 — stale 0이 pending 2를 덮지 않게.
                window.setTimeout(() => {
                  const latest =
                    filteredRowsRef.current.find((r) => String(r.row_id) === rowId) ||
                    row;
                  markRowReviewed(latest);
                }, 0);
              }}
            >
              {sheet ? (
                <DataSheetGrid
                  value={filteredRows}
                  columns={gridColumns as never}
                  rowKey={({ rowData }) => String((rowData as DeskRow).row_id)}
                  onChange={(value, ops) => onGridChange(value as DeskRow[], ops as never)}
                  onActiveCellChange={({ cell }) => {
                    if (cell == null) {
                      setActiveCell(null);
                      return;
                    }
                    setActiveCell({ row: cell.row, col: cell.col });
                    const row = filteredRowsRef.current[cell.row] || filteredRows[cell.row];
                    if (row?.row_id) focusDeskRow(row);
                  }}
                  height={gridHeight}
                  rowHeight={26}
                  headerRowHeight={30}
                  rowClassName={({ rowData, rowIndex }) => {
                    const row = rowData as DeskRow;
                    const tone = rowTone(String(row.desk_status));
                    const classes = [`order-desk-row-${tone}`];
                    // 화면에 보이는 순서 기준 2,4,6…번째 줄 (필터해도 번갈아 표시).
                    if (rowIndex % 2 === 1) classes.push("order-desk-row-even");
                    if (row.row_id === selectedRowId) classes.push("order-desk-row-active");
                    const excelRow = Number(row.excel_row);
                    const sim =
                      Number.isFinite(excelRow) ? similarityByExcelRow.get(excelRow) : undefined;
                    if (sim) {
                      const colorIdx = Math.max(0, SIM_COLORS.indexOf(sim.color));
                      classes.push("order-desk-row-sim", `order-desk-row-sim-${colorIdx}`);
                    }
                    return classes.join(" ");
                  }}
                  gutterColumn={{
                    minWidth: 40,
                    component: ({ rowIndex }) => {
                      const row = filteredRows[rowIndex];
                      const active = row?.row_id === selectedRowId;
                      const excelRow = Number(row?.excel_row);
                      const sim =
                        Number.isFinite(excelRow) && similarityByExcelRow.has(excelRow)
                          ? similarityByExcelRow.get(excelRow)
                          : null;
                      return (
                        <button
                          type="button"
                          className={`order-desk-gutter ${active ? "is-active" : ""}`}
                          style={sim ? { boxShadow: `inset 3px 0 0 ${sim.color}` } : undefined}
                          onMouseDown={(e) => {
                            e.stopPropagation();
                            focusDeskRow(row);
                          }}
                        >
                          {rowIndex + 1}
                        </button>
                      );
                    },
                  }}
                  lockRows
                />
              ) : (
                <div className="order-desk-empty">불러오는 중…</div>
              )}
            </div>
          </div>

          <div
            className="order-desk-splitter is-slicer"
            onMouseDown={onSlicerWidthResizeStart}
            role="separator"
            aria-orientation="vertical"
            aria-label="필터 패널 너비 조절"
          />
          <aside
            ref={slicersPaneRef}
            className="order-desk-slicers"
            style={{ width: slicerPaneWidth, flexBasis: slicerPaneWidth }}
            aria-label="거래처·상품 필터"
          >
            <section
              className="order-desk-slicer is-supplier"
              style={
                supplierSlicerHeight == null
                  ? undefined
                  : { height: supplierSlicerHeight, flex: `0 0 ${supplierSlicerHeight}px` }
              }
            >
              <header className="order-desk-slicer-head">
                <strong>거래처명</strong>
                <span>{selectedSuppliers.length || "전체"}</span>
              </header>
              <input
                value={supplierSearch}
                onChange={(e) => setSupplierSearch(e.target.value)}
                placeholder="거래처 검색"
              />
              <div className="order-desk-filter-actions">
                <button
                  type="button"
                  className={supplierStatusQuick === "" ? "is-active" : ""}
                  onClick={() => {
                    setSupplierStatusQuick("");
                    setSuppliersAndSync([]);
                  }}
                >
                  전체
                </button>
                <button
                  type="button"
                  className={supplierStatusQuick === "ok" ? "is-active" : ""}
                  onClick={() => {
                    setSupplierStatusQuick("ok");
                    setSuppliersAndSync(
                      supplierStats.filter((s) => s.tone === "ok").map((s) => s.name),
                    );
                  }}
                >
                  정상등록
                </button>
                <button
                  type="button"
                  className={supplierStatusQuick === "review" ? "is-active" : ""}
                  onClick={() => {
                    setSupplierStatusQuick("review");
                    setSuppliersAndSync(
                      supplierStats.filter((s) => s.tone === "review").map((s) => s.name),
                    );
                  }}
                >
                  검수필요
                </button>
                <button
                  type="button"
                  className={supplierStatusQuick === "missing_pdf" ? "is-active" : ""}
                  onClick={() => {
                    setSupplierStatusQuick("missing_pdf");
                    setSuppliersAndSync(
                      supplierStats.filter((s) => s.tone === "missing").map((s) => s.name),
                    );
                  }}
                >
                  장끼없음
                </button>
                <button type="button" onClick={() => setSuppliersAndSync([])}>
                  해제
                </button>
              </div>
              <ul className="order-desk-filter-list">
                {supplierFilterOptions.map((item) => {
                  const checked = selectedSuppliers.includes(item.name);
                  return (
                    <li key={item.name}>
                      <button
                        type="button"
                        className={`order-desk-filter-item tone-${item.tone}${
                          checked ? " is-selected" : ""
                        }`}
                        onClick={(e) => {
                          const next = applyExclusiveSelect(
                            selectedSuppliers,
                            item.name,
                            e.ctrlKey || e.metaKey,
                          );
                          setSuppliersAndSync(next);
                        }}
                      >
                        <i className={`order-desk-status-dot tone-${item.tone}`} aria-hidden />
                        <span>{item.name}</span>
                        <em>
                          {item.tone === "review"
                            ? `검수 ${item.review}건`
                            : item.tone === "ok"
                              ? "정상등록"
                              : item.tone === "missing"
                                ? "장끼없음"
                                : `${item.total}`}
                          {item.unregistered > 0 ? ` · 미등록 ${item.unregistered}` : ""}
                        </em>
                      </button>
                    </li>
                  );
                })}
              </ul>
              {/* 검색·상태 필터로 목록이 줄어도 칸 높이가 출렁이지 않게 빈 자리를 유지한다. */}
              <div
                className="order-desk-slicer-spacer"
                style={{
                  flexBasis: Math.max(0, supplierStats.length - supplierFilterOptions.length) * 26.25,
                }}
                aria-hidden
              />
            </section>

            <div
              className="order-desk-splitter is-slicer-vertical"
              onMouseDown={onSlicerHeightResizeStart}
              onDoubleClick={() => setManualSlicer(null)}
              title="끌어서 높이 조절 · 더블클릭하면 자동 맞춤"
              role="separator"
              aria-orientation="horizontal"
              aria-label="거래처·상품 필터 높이 조절"
            />

            <section className="order-desk-slicer is-product">
              <header className="order-desk-slicer-head">
                <strong>상품명</strong>
                <span>{selectedProducts.length || "전체"}</span>
              </header>
              <input
                value={productSearch}
                onChange={(e) => setProductSearch(e.target.value)}
                placeholder="상품명 검색"
              />
              <div className="order-desk-filter-actions">
                <button
                  type="button"
                  onClick={() => setSelectedProducts(productStats.map((p) => p.name))}
                >
                  전체
                </button>
                <button type="button" onClick={() => setSelectedProducts([])}>
                  해제
                </button>
              </div>
              <ul className="order-desk-filter-list">
                {productFilterOptions.map((item) => {
                  const checked = selectedProducts.includes(item.name);
                  return (
                    <li key={item.name}>
                      <button
                        type="button"
                        className={`order-desk-filter-item${checked ? " is-selected" : ""}`}
                        onClick={(e) => {
                          setSelectedProducts((prev) =>
                            applyExclusiveSelect(prev, item.name, e.ctrlKey || e.metaKey),
                          );
                        }}
                      >
                        <span>{item.name}</span>
                        <em>{item.total}</em>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </section>
          </aside>
        </div>
      </div>
    </div>
  );
}
