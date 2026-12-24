/**
 * API client for local UI, LAN UI, and Vercel → Local OCR Agent.
 *
 * Token storage (Vercel ↔ Local Agent on loopback):
 * - The agent runs on a different origin than the Vercel page, so an HttpOnly
 *   cookie set by the agent is not sent on cross-origin fetch without
 *   credentialed CORS + shared site — not available for loopback pairing.
 * - Browser cache: localStorage key saip.agentToken (session convenience).
 * - PC store: Windows Credential Manager via agent; POST /api/agent/session/restore
 *   rehydrates when localStorage is empty but this PC is already paired.
 * - Risk: XSS on the Vercel origin could read the token. Mitigations:
 *   no user HTML injection, revoke/re-pair, token never logged, Origin+Host
 *   checks on the agent. Prefer revoke if a device is shared/untrusted.
 *
 * Port transition (8000 → 18000):
 * - Preferred / default: 18000 (new Agent).
 * - Legacy fallback: 8000 (old Agent still installed).
 * - Probe both; if both respond, prefer 18000.
 */

/** New Agent default port. */
export const AGENT_API_PORT_PREFERRED = 18000;
/** Old Agent compatibility port. */
export const AGENT_API_PORT_LEGACY = 8000;
export const AGENT_API_PORTS = [AGENT_API_PORT_PREFERRED, AGENT_API_PORT_LEGACY] as const;

const RAW_API_BASE = (
  process.env.NEXT_PUBLIC_API_URL ?? `http://127.0.0.1:${AGENT_API_PORT_PREFERRED}`
).replace(/\/$/, "");

/** Build-time / SSR default. Prefer `getApiBase()` / `resolveApiBase()` in browser code. */
export const API_BASE = RAW_API_BASE;

export const APP_VERSION = "0.2.10";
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

export type AgentPortProbeResult = {
  /** Selected API base, or null when none responded. */
  base: string | null;
  preferredBase: string;
  legacyBase: string;
  preferredOk: boolean;
  legacyOk: boolean;
  activePort: number | null;
};

let cachedApiBase: string | null = null;
let cachedProbe: AgentPortProbeResult | null = null;

export function isOperationsHost(hostname?: string): boolean {
  const host = hostname ?? (typeof window !== "undefined" ? window.location.hostname : "");
  return host === OPERATIONS_HOST;
}

export function clearApiBaseCache(): void {
  cachedApiBase = null;
  cachedProbe = null;
}

export function getCachedApiBase(): string | null {
  return cachedApiBase;
}

export function getCachedPortProbe(): AgentPortProbeResult | null {
  return cachedProbe;
}

/** Replace or append port on an http(s) base URL. */
export function withAgentApiPort(base: string, port: number): string {
  const trimmed = base.replace(/\/$/, "");
  try {
    const url = new URL(trimmed);
    url.port = String(port);
    return url.origin;
  } catch {
    return trimmed.replace(/:\d+$/, `:${port}`);
  }
}

/**
 * Candidate bases in preference order: 18000 first, then 8000.
 * Empty when this page must not talk to a local agent.
 */
export function getAgentApiCandidateBases(
  hostname?: string,
  protocol?: string,
): string[] {
  if (typeof window === "undefined" && hostname == null) {
    return [withAgentApiPort(RAW_API_BASE, AGENT_API_PORT_PREFERRED)];
  }
  const host =
    hostname ?? (typeof window !== "undefined" ? window.location.hostname : "127.0.0.1");
  const proto =
    protocol ?? (typeof window !== "undefined" ? window.location.protocol : "http:");
  const isLoopback = host === "localhost" || host === "127.0.0.1";
  const isPrivateLan = PRIVATE_LAN_RE.test(host);

  if (isPrivateLan) {
    return [
      `${proto}//${host}:${AGENT_API_PORT_PREFERRED}`,
      `${proto}//${host}:${AGENT_API_PORT_LEGACY}`,
    ];
  }

  if (isOperationsHost(host)) {
    return [
      `http://127.0.0.1:${AGENT_API_PORT_PREFERRED}`,
      `http://127.0.0.1:${AGENT_API_PORT_LEGACY}`,
    ];
  }

  // Other remote HTTPS pages must not call a bare HTTP API.
  if (!isLoopback && proto === "https:" && RAW_API_BASE.startsWith("http://")) {
    return [];
  }

  if (!isLoopback && LOCAL_API_RE.test(RAW_API_BASE) && !isOperationsHost(host)) {
    // Preview vercel.app etc. — do not attach to this PC's agent.
    if (host.endsWith(".vercel.app")) return [];
  }

  if (isLoopback || LOCAL_API_RE.test(RAW_API_BASE)) {
    const loopHost = RAW_API_BASE.includes("localhost") ? "localhost" : "127.0.0.1";
    const loopProto = RAW_API_BASE.startsWith("https:") ? "https:" : "http:";
    return [
      `${loopProto}//${loopHost}:${AGENT_API_PORT_PREFERRED}`,
      `${loopProto}//${loopHost}:${AGENT_API_PORT_LEGACY}`,
    ];
  }

  // Non-loopback custom API URL: single base, no dual-port rewrite.
  return [RAW_API_BASE];
}

/**
 * Sync preferred base (18000) before/without probe. After `resolveApiBase`,
 * returns the cached live base (may be 8000).
 */
export function getApiBase(): string {
  if (cachedApiBase) return cachedApiBase;
  const candidates = getAgentApiCandidateBases();
  return candidates[0] ?? "";
}

export function isApiConfigured(): boolean {
  return Boolean(getApiBase());
}

export function isAgentApiUrl(url: string): boolean {
  try {
    const parsed = new URL(url, typeof window !== "undefined" ? window.location.href : undefined);
    const hostOk =
      parsed.hostname === "127.0.0.1" ||
      parsed.hostname === "localhost" ||
      PRIVATE_LAN_RE.test(parsed.hostname);
    if (!hostOk) return false;
    const port = parsed.port
      ? Number(parsed.port)
      : parsed.protocol === "https:"
        ? 443
        : 80;
    return (
      port === AGENT_API_PORT_PREFERRED || port === AGENT_API_PORT_LEGACY
    );
  } catch {
    return (
      url.startsWith(`http://127.0.0.1:${AGENT_API_PORT_PREFERRED}`) ||
      url.startsWith(`http://127.0.0.1:${AGENT_API_PORT_LEGACY}`) ||
      url.startsWith(`http://localhost:${AGENT_API_PORT_PREFERRED}`) ||
      url.startsWith(`http://localhost:${AGENT_API_PORT_LEGACY}`)
    );
  }
}

/** Pick 18000 when both ok; else whichever responded; else null. */
export function pickPreferredAgentBase(probe: {
  preferredBase: string;
  legacyBase: string;
  preferredOk: boolean;
  legacyOk: boolean;
}): { base: string | null; activePort: number | null } {
  if (probe.preferredOk) {
    return { base: probe.preferredBase, activePort: AGENT_API_PORT_PREFERRED };
  }
  if (probe.legacyOk) {
    return { base: probe.legacyBase, activePort: AGENT_API_PORT_LEGACY };
  }
  return { base: null, activePort: null };
}

async function probeHealthAt(base: string, timeoutMs: number): Promise<boolean> {
  if (!base || typeof window === "undefined") return false;
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(`${base}/health`, { signal: controller.signal });
    return response.ok;
  } catch {
    return false;
  } finally {
    window.clearTimeout(timer);
  }
}

/**
 * Probe 18000 and 8000 (parallel). Prefer 18000 when both respond.
 * Caches the selected base for subsequent `getApiBase()` / `fetchApi`.
 */
export async function resolveApiBase(options?: {
  timeoutMs?: number;
  force?: boolean;
}): Promise<AgentPortProbeResult> {
  const timeoutMs = options?.timeoutMs ?? 2500;
  const force = options?.force ?? false;
  if (!force && cachedProbe) return cachedProbe;

  const candidates = getAgentApiCandidateBases();
  if (candidates.length === 0) {
    const empty: AgentPortProbeResult = {
      base: null,
      preferredBase: "",
      legacyBase: "",
      preferredOk: false,
      legacyOk: false,
      activePort: null,
    };
    cachedApiBase = null;
    cachedProbe = empty;
    return empty;
  }

  const preferredBase =
    candidates.find((c) => c.endsWith(`:${AGENT_API_PORT_PREFERRED}`)) ?? candidates[0];
  const legacyBase =
    candidates.find((c) => c.endsWith(`:${AGENT_API_PORT_LEGACY}`)) ??
    (candidates.length > 1 ? candidates[1] : withAgentApiPort(preferredBase, AGENT_API_PORT_LEGACY));

  // Single non-dual base (custom remote): probe only that base.
  if (candidates.length === 1 && !candidates[0].endsWith(`:${AGENT_API_PORT_PREFERRED}`) && !candidates[0].endsWith(`:${AGENT_API_PORT_LEGACY}`)) {
    const ok = await probeHealthAt(candidates[0], timeoutMs);
    const result: AgentPortProbeResult = {
      base: ok ? candidates[0] : null,
      preferredBase: candidates[0],
      legacyBase: "",
      preferredOk: ok,
      legacyOk: false,
      activePort: ok ? Number(new URL(candidates[0]).port || 0) || null : null,
    };
    cachedApiBase = result.base;
    cachedProbe = result;
    return result;
  }

  const [preferredOk, legacyOk] = await Promise.all([
    probeHealthAt(preferredBase, timeoutMs),
    candidates.length > 1 || legacyBase !== preferredBase
      ? probeHealthAt(legacyBase, timeoutMs)
      : Promise.resolve(false),
  ]);

  const picked = pickPreferredAgentBase({
    preferredBase,
    legacyBase,
    preferredOk,
    legacyOk,
  });

  const result: AgentPortProbeResult = {
    base: picked.base,
    preferredBase,
    legacyBase,
    preferredOk,
    legacyOk,
    activePort: picked.activePort,
  };
  cachedApiBase = result.base;
  cachedProbe = result;
  return result;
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
  const probe = await resolveApiBase({ timeoutMs, force: true });
  return Boolean(probe.base);
}

export async function fetchAgentStatus(timeoutMs = 2500): Promise<AgentStatus | null> {
  try {
    if (!getApiBase()) {
      const probe = await resolveApiBase({ timeoutMs, force: false });
      if (!probe.base) return null;
    }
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
 * when the page is the operations Vercel host. Allows both :18000 and :8000.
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
    if (!isAgentApiUrl(url)) return original(input, init);
    const headers = new Headers(init?.headers || {});
    for (const [key, value] of Object.entries(authHeaders())) {
      if (!headers.has(key)) headers.set(key, value);
    }
    return original(input, { ...init, headers });
  };
  w.__saipFetchPatched = true;
}

export type ConnectionHelpContext = {
  preferredOk?: boolean | null;
  legacyOk?: boolean | null;
  activePort?: number | null;
};

export function connectionHelpMessage(kind: string, ctx?: ConnectionHelpContext): string {
  switch (kind) {
    case "agent_starting":
      return "Local OCR Agent가 기동 중입니다. Windows 로그인 후 자동 실행을 기다리는 중이며, 잠시 후 자동으로 연결됩니다.";
    case "agent_down": {
      const preferredOk = ctx?.preferredOk;
      const legacyOk = ctx?.legacyOk;
      if (preferredOk === false && legacyOk === false) {
        return `Local OCR Agent에 연결할 수 없습니다. 신규 포트(:${AGENT_API_PORT_PREFERRED})와 구버전 포트(:${AGENT_API_PORT_LEGACY}) 모두 응답이 없습니다. Setup을 설치하거나 Agent 바로가기를 실행한 뒤 새로고침하세요.`;
      }
      if (preferredOk === false && legacyOk == null) {
        return `Local OCR Agent(:${AGENT_API_PORT_PREFERRED})에 연결할 수 없습니다. 에이전트 실행 여부와 방화벽을 확인하세요.`;
      }
      return `Local OCR Agent가 꺼져 있습니다. Setup을 설치하거나 바탕화면 Agent 바로가기를 실행한 뒤 새로고침하세요. (:${AGENT_API_PORT_PREFERRED} 우선, :${AGENT_API_PORT_LEGACY} 호환)`;
    }
    case "pairing_required":
      return "최초 연결이 필요합니다. 바탕화면 '동대문 연결코드'로 코드를 확인한 뒤 아래에 입력하세요. (한 번만)";
    case "token_revoked":
      return "인증이 폐기되었거나 PC 저장 토큰을 읽을 수 없습니다. 새 연결 코드로 다시 페어링하세요.";
    case "code_expired":
      return "연결 코드가 만료되었습니다. PC에서 새 코드를 생성하세요.";
    case "lna_denied":
      return "브라우저가 로컬 네트워크 접근을 거부했습니다. 사이트 설정에서 로컬 네트워크 접근을 허용하세요.";
    case "network":
      return `Local Agent에 연결할 수 없습니다. :${AGENT_API_PORT_PREFERRED}(신규) / :${AGENT_API_PORT_LEGACY}(구버전) 실행 여부와 방화벽을 확인하세요.`;
    default:
      return "Local Agent 연결에 문제가 있습니다. 에이전트를 실행했는지 확인하세요.";
  }
}
