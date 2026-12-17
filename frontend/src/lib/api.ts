const RAW_API_BASE = (process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000").replace(
  /\/$/,
  "",
);

/** Build-time / SSR default. Prefer `getApiBase()` in browser code. */
export const API_BASE = RAW_API_BASE;

export const APP_VERSION = "0.2.0";

const LOCAL_API_RE = /^(https?:\/\/)?(127\.0\.0\.1|localhost)(:\d+)?/i;
const PRIVATE_LAN_RE =
  /^(192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3})$/;

/**
 * Resolve API base for the current browser page.
 * - localhost UI → local API (127.0.0.1:8000)
 * - LAN UI (http://192.168.x.x:3000) → same host :8000 (this PC's backend)
 * - Vercel HTTPS + localhost API → "" (offline shell; cannot reach this PC)
 */
export function getApiBase(): string {
  if (typeof window === "undefined") return RAW_API_BASE;
  const { protocol, hostname } = window.location;
  const isLoopback = hostname === "localhost" || hostname === "127.0.0.1";
  const isVercel = hostname.endsWith(".vercel.app");
  const isPrivateLan = PRIVATE_LAN_RE.test(hostname);

  if (isPrivateLan) {
    return `${protocol}//${hostname}:8000`;
  }

  if (isVercel) {
    if (LOCAL_API_RE.test(RAW_API_BASE) || RAW_API_BASE.startsWith("http://")) {
      return "";
    }
    return RAW_API_BASE;
  }

  if (
    !isLoopback &&
    protocol === "https:" &&
    RAW_API_BASE.startsWith("http://")
  ) {
    return "";
  }

  return RAW_API_BASE;
}

export function isApiConfigured(): boolean {
  return Boolean(getApiBase());
}

export async function fetchApi(
  path: string,
  init?: RequestInit & { timeoutMs?: number },
): Promise<Response> {
  const base = getApiBase();
  if (!base) {
    throw new Error("API 서버가 설정되지 않았습니다. PC에서 백엔드를 실행한 뒤 로컬 UI로 접속하세요.");
  }
  const { timeoutMs = 8000, signal: outerSignal, ...rest } = init ?? {};
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  if (outerSignal) {
    if (outerSignal.aborted) controller.abort();
    else outerSignal.addEventListener("abort", () => controller.abort(), { once: true });
  }
  try {
    return await fetch(`${base}${path.startsWith("/") ? path : `/${path}`}`, {
      ...rest,
      signal: controller.signal,
    });
  } finally {
    window.clearTimeout(timer);
  }
}

export async function checkHealth(timeoutMs = 2500): Promise<boolean> {
  const base = getApiBase();
  if (!base) return false;
  try {
    const response = await fetchApi("/health", { timeoutMs });
    return response.ok;
  } catch {
    return false;
  }
}

export async function responseMessage(response: Response): Promise<string> {
  const body = await response.json().catch(() => null);
  return typeof body?.detail === "string"
    ? body.detail
    : `요청에 실패했습니다 (${response.status}).`;
}

export function todayLabel(date: Date): string {
  const week = ["일", "월", "화", "수", "목", "금", "토"][date.getDay()];
  return `${date.getFullYear()}년 ${date.getMonth() + 1}월 ${date.getDate()}일 (${week})`;
}

export function exportDownloadUrl(apiBase: string, exportId: string, kind: string): string {
  return `${apiBase}/api/receiving/exports/${exportId}/${kind}`;
}

/** MMDD stamp for download labels — e.g. 1217. */
export function exportDateStamp(date: Date = new Date()): string {
  const mm = String(date.getMonth() + 1).padStart(2, "0");
  const dd = String(date.getDate()).padStart(2, "0");
  return `${mm}${dd}`;
}
