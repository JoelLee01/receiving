/**
 * API client for local UI, LAN UI, and Vercel → Local OCR Agent.
 *
 * Token storage (Vercel ↔ http://127.0.0.1:8000):
 * - The agent runs on a different origin than the Vercel page, so an HttpOnly
 *   cookie set by the agent is not sent on cross-origin fetch without
 *   credentialed CORS + shared site — not available for loopback pairing.
 * - Browser cache: localStorage key saip.agentToken (session convenience).
 * - PC store: Windows Credential Manager via agent; POST /api/agent/session/restore
 *   rehydrates when localStorage is empty but this PC is already paired.
 * - Risk: XSS on the Vercel origin could read the token. Mitigations:
 *   no user HTML injection, revoke/re-pair, token never logged, Origin+Host
 *   checks on the agent. Prefer revoke if a device is shared/untrusted.
 */

const RAW_API_BASE = (process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000").replace(
  /\/$/,
  "",
);

/** Build-time / SSR default. Prefer `getApiBase()` in browser code. */
export const API_BASE = RAW_API_BASE;

export const APP_VERSION = "0.2.5";
export const OPERATIONS_HOST = "ocr-receiving.vercel.app";
export const OPERATIONS_ORIGIN = `https://${OPERATIONS_HOST}`;
export const AGENT_TOKEN_KEY = "saip.agentToken";

const LOCAL_API_RE = /^(https?:\/\/)?(127\.0\.0\.1|localhost)(:\d+)?/i;
const PRIVATE_LAN_RE =
  /^(192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3})$/;

export type AgentStatus = {
  ok: boolean;
  agent?: boolean;
  version?: string;
  bind_mode?: string;
  bind_host?: string;
  paired?: boolean;
  pairing_code_active?: boolean;
  ocr_ready?: boolean | null;
  ocr_device?: string | null;
  storage_path?: string;
  disk_free_bytes?: number | null;
  rate_limited?: boolean;
  retry_after_sec?: number;
  operations_origin?: string;
};

export function isOperationsHost(hostname?: string): boolean {
  const host = hostname ?? (typeof window !== "undefined" ? window.location.hostname : "");
  return host === OPERATIONS_HOST;
}

/**
 * Resolve API base for the current browser page.
 * - localhost UI → local API
 * - LAN UI → same host :8000
 * - Vercel operations host → http://127.0.0.1:8000 (Local Agent on this PC)
 */
export function getApiBase(): string {
  if (typeof window === "undefined") return RAW_API_BASE;
  const { protocol, hostname } = window.location;
  const isLoopback = hostname === "localhost" || hostname === "127.0.0.1";
  const isPrivateLan = PRIVATE_LAN_RE.test(hostname);

  if (isPrivateLan) {
    return `${protocol}//${hostname}:8000`;
  }

  if (isOperationsHost(hostname)) {
    return "http://127.0.0.1:8000";
  }

  // Other remote HTTPS pages must not call a bare HTTP API.
  if (!isLoopback && protocol === "https:" && RAW_API_BASE.startsWith("http://")) {
    return "";
  }

  if (!isLoopback && LOCAL_API_RE.test(RAW_API_BASE) && !isOperationsHost(hostname)) {
    // Preview vercel.app etc. — do not attach to this PC's agent.
    if (hostname.endsWith(".vercel.app")) return "";
  }

  return RAW_API_BASE;
}

export function isApiConfigured(): boolean {
  return Boolean(getApiBase());
}

export function getStoredAgentToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    const value = window.localStorage.getItem(AGENT_TOKEN_KEY);
    return value?.trim() || null;
  } catch {
    return null;
  }
}

export function setStoredAgentToken(token: string | null): void {
  if (typeof window === "undefined") return;
  try {
    if (!token) window.localStorage.removeItem(AGENT_TOKEN_KEY);
    else window.localStorage.setItem(AGENT_TOKEN_KEY, token);
  } catch {
    // ignore quota / private mode
  }
}

export function authHeaders(): Record<string, string> {
  if (!isOperationsHost()) return {};
  const token = getStoredAgentToken();
  if (!token) return {};
  return { Authorization: `Bearer ${token}` };
}

export async function fetchApi(
  path: string,
  init?: RequestInit & { timeoutMs?: number },
): Promise<Response> {
  const base = getApiBase();
  if (!base) {
    throw new Error("API 서버가 설정되지 않았습니다. Local OCR Agent를 실행하세요.");
  }
  const { timeoutMs = 8000, signal: outerSignal, headers, ...rest } = init ?? {};
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  if (outerSignal) {
    if (outerSignal.aborted) controller.abort();
    else outerSignal.addEventListener("abort", () => controller.abort(), { once: true });
  }
  const mergedHeaders = new Headers(headers || {});
  const auth = authHeaders();
  for (const [key, value] of Object.entries(auth)) {
    if (!mergedHeaders.has(key)) mergedHeaders.set(key, value);
  }
  try {
    return await fetch(`${base}${path.startsWith("/") ? path : `/${path}`}`, {
      ...rest,
      headers: mergedHeaders,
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

export async function fetchAgentStatus(timeoutMs = 2500): Promise<AgentStatus | null> {
  try {
    const response = await fetchApi("/api/agent/status", { timeoutMs });
    if (!response.ok) return null;
    return (await response.json()) as AgentStatus;
  } catch {
    return null;
  }
}

export async function confirmAgentPairing(code: string): Promise<{ ok: boolean; error?: string; token?: string }> {
  const response = await fetchApi("/api/agent/pairing/confirm", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code: code.trim() }),
    timeoutMs: 8000,
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = body?.detail;
    const err =
      typeof detail === "object" && detail && "error" in detail
        ? String((detail as { error: string }).error)
        : typeof detail === "string"
          ? detail
          : "pairing_failed";
    return { ok: false, error: err };
  }
  const token = typeof body?.token === "string" ? body.token : null;
  if (token) setStoredAgentToken(token);
  return { ok: true, token: token || undefined };
}

/** Rehydrate bearer from this PC's Credential Manager when already paired. */
export async function restoreAgentSession(): Promise<{ ok: boolean; error?: string; token?: string }> {
  if (!isOperationsHost()) return { ok: false, error: "forbidden" };
  try {
    const response = await fetchApi("/api/agent/session/restore", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
      timeoutMs: 5000,
    });
    const body = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = body?.detail;
      const err =
        typeof detail === "object" && detail && "error" in detail
          ? String((detail as { error: string }).error)
          : typeof detail === "string"
            ? detail
            : "pairing_required";
      return { ok: false, error: err };
    }
    const token = typeof body?.token === "string" ? body.token : null;
    if (token) setStoredAgentToken(token);
    return { ok: true, token: token || undefined };
  } catch {
    return { ok: false, error: "network" };
  }
}

export async function responseMessage(response: Response): Promise<string> {
  const body = await response.json().catch(() => null);
  if (typeof body?.detail === "string") return body.detail;
  if (body?.detail && typeof body.detail === "object" && body.detail.error) {
    const map: Record<string, string> = {
      invalid_code: "연결 코드가 올바르지 않습니다.",
      code_expired: "연결 코드가 만료되었습니다. PC에서 새 코드를 만드세요.",
      code_already_used: "이미 사용된 코드입니다. 새 코드를 만드세요.",
      rate_limited: "시도가 너무 많습니다. 잠시 후 다시 시도하세요.",
      pairing_required: "Local Agent와 페어링이 필요합니다.",
    };
    return map[String(body.detail.error)] || `요청에 실패했습니다 (${response.status}).`;
  }
  return `요청에 실패했습니다 (${response.status}).`;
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

/**
 * Patch window.fetch so all calls to the Local Agent include the bearer token
 * when the page is the operations Vercel host. Avoids rewriting every workbench.
 */
export function installAgentFetchAuthPatch(): void {
  if (typeof window === "undefined") return;
  const w = window as Window & { __saipFetchPatched?: boolean };
  if (w.__saipFetchPatched) return;
  if (!isOperationsHost()) return;
  const original = window.fetch.bind(window);
  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const url =
      typeof input === "string"
        ? input
        : input instanceof URL
          ? input.href
          : input.url;
    const toAgent =
      url.startsWith("http://127.0.0.1:8000") ||
      url.startsWith("http://localhost:8000");
    if (!toAgent) return original(input, init);
    const headers = new Headers(init?.headers || {});
    for (const [key, value] of Object.entries(authHeaders())) {
      if (!headers.has(key)) headers.set(key, value);
    }
    return original(input, { ...init, headers });
  };
  w.__saipFetchPatched = true;
}

export function connectionHelpMessage(kind: string): string {
  switch (kind) {
    case "agent_starting":
      return "Local OCR Agent가 기동 중입니다. Windows 로그인 후 자동 실행을 기다리는 중이며, 잠시 후 자동으로 연결됩니다.";
    case "agent_down":
      return "Local OCR Agent가 꺼져 있습니다. Setup을 설치하거나 바탕화면 Agent 바로가기를 실행한 뒤 새로고침하세요.";
    case "pairing_required":
      return "최초 연결이 필요합니다. 바탕화면 '동대문 연결코드'로 코드를 확인한 뒤 아래에 입력하세요. (한 번만)";
    case "token_revoked":
      return "인증이 폐기되었거나 PC 저장 토큰을 읽을 수 없습니다. 새 연결 코드로 다시 페어링하세요.";
    case "code_expired":
      return "연결 코드가 만료되었습니다. PC에서 새 코드를 생성하세요.";
    case "lna_denied":
      return "브라우저가 로컬 네트워크 접근을 거부했습니다. 사이트 설정에서 로컬 네트워크 접근을 허용하세요.";
    case "network":
      return "Local Agent에 연결할 수 없습니다. 에이전트 실행 여부와 방화벽을 확인하세요.";
    default:
      return "Local Agent 연결에 문제가 있습니다. 에이전트를 실행했는지 확인하세요.";
  }
}
