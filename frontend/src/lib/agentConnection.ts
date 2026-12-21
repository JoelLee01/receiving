import type { AgentStatus } from "./api";

export type AgentPhase =
  | "checking"
  | "agent_starting"
  | "not_installed_or_unreachable"
  | "installed_not_running"
  | "running_unpaired"
  | "pairing"
  | "connected"
  | "ocr_warming"
  | "ocr_ready"
  | "update_available"
  | "error";

export type AgentConnectionState = {
  mode: "local" | "operations";
  healthOk: boolean | null;
  agent: AgentStatus | null;
  paired: boolean;
  helpKind: string | null;
  phase: AgentPhase;
  latestVersion?: string | null;
  /** Live Agent port after dual-port probe (18000 preferred, 8000 fallback). */
  activePort?: number | null;
  preferredPortOk?: boolean | null;
  legacyPortOk?: boolean | null;
};

export function resolveAgentPhase(input: {
  mode: "local" | "operations";
  healthOk: boolean | null;
  paired: boolean;
  agent: AgentStatus | null;
  pairingInProgress?: boolean;
  latestVersion?: string | null;
  agentStarting?: boolean;
}): AgentPhase {
  if (input.healthOk == null) return "checking";
  if (!input.healthOk) {
    return input.agentStarting ? "agent_starting" : "not_installed_or_unreachable";
  }
  if (input.mode === "operations" && !input.paired) {
    return input.pairingInProgress ? "pairing" : "running_unpaired";
  }
  if (input.agent?.ocr_ready === false) return "ocr_warming";
  const installed = input.agent?.version;
  if (
    installed &&
    input.latestVersion &&
    installed !== input.latestVersion
  ) {
    return "update_available";
  }
  if (input.agent?.ocr_ready === true) return "ocr_ready";
  return "connected";
}

export function phaseTitle(phase: AgentPhase): string {
  switch (phase) {
    case "checking":
      return "연결 확인 중…";
    case "agent_starting":
      return "Agent 기동 중…";
    case "not_installed_or_unreachable":
      return "프로그램 미설치 또는 Agent 미실행";
    case "installed_not_running":
      return "설치됨 · Agent 미실행";
    case "running_unpaired":
      return "Agent 실행 중 · 최초 페어링 필요";
    case "pairing":
      return "페어링 진행 중";
    case "connected":
      return "Local Agent 연결됨";
    case "ocr_warming":
      return "OCR 모델 준비 중";
    case "ocr_ready":
      return "OCR 사용 가능";
    case "update_available":
      return "업데이트 권장";
    case "error":
      return "연결 오류";
    default:
      return "연결 상태";
  }
}
