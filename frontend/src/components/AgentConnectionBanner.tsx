"use client";

import { useState } from "react";
import { confirmAgentPairing, connectionHelpMessage } from "../lib/api";
import { phaseTitle, type AgentConnectionState } from "../lib/agentConnection";
import AgentInstallPanel from "./AgentInstallPanel";

type Props = {
  connection: AgentConnectionState;
  onPaired: () => void;
};

export default function AgentConnectionBanner({ connection, onPaired }: Props) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  if (connection.mode !== "operations") {
    if (connection.healthOk !== false) return null;
    const portHint =
      connection.preferredPortOk === false && connection.legacyPortOk === false
        ? ":18000(신규)·:8000(구버전) 모두 응답 없음"
        : ":18000 우선, :8000 호환";
    return (
      <div className="saip-offline-banner" role="status">
        <strong>백엔드 연결 안 됨</strong>
        <span>이 PC에서 Local API({portHint})를 켠 뒤 새로고침하세요.</span>
      </div>
    );
  }

  const agentUp = connection.healthOk === true;
  const paired = connection.paired;
  const phase = connection.phase;
  const version = connection.agent?.version;
  const agentStarting = phase === "agent_starting";
  // New PCs often land in agent_starting for ~90s before "unreachable".
  // Always offer Setup download there so BE/new PCs are not stuck without an installer.
  const showInstall =
    phase === "not_installed_or_unreachable" ||
    phase === "update_available" ||
    phase === "running_unpaired" ||
    phase === "checking" ||
    phase === "agent_starting";

  async function submitPairing(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = await confirmAgentPairing(code);
      if (!result.ok) {
        setError(connectionHelpMessage(result.error || "pairing_required"));
        return;
      }
      setCode("");
      onPaired();
    } catch {
      setError(connectionHelpMessage("network"));
    } finally {
      setBusy(false);
    }
  }

  const okPhases = phase === "connected" || phase === "ocr_ready" || phase === "ocr_warming" || phase === "update_available";

  return (
    <>
      <div className={`saip-agent-banner ${okPhases && paired ? "is-ok" : "is-bad"}`} role="status">
        <div className="saip-agent-banner-text">
          <strong>{phaseTitle(phase)}</strong>
          <span>
            {paired && agentUp
              ? `OCR ${connection.agent?.ocr_ready ? "실행 가능" : "준비 중"}${version ? ` · Agent v${version}` : ""}${
                  connection.activePort ? ` · :${connection.activePort}` : ""
                }`
              : connection.helpKind
                ? connectionHelpMessage(connection.helpKind, {
                    preferredOk: connection.preferredPortOk,
                    legacyOk: connection.legacyPortOk,
                    activePort: connection.activePort,
                  })
                : !agentUp
                  ? connectionHelpMessage("agent_down", {
                      preferredOk: connection.preferredPortOk,
                      legacyOk: connection.legacyPortOk,
                    })
                  : connectionHelpMessage("pairing_required")}
          </span>
          {!paired && agentUp ? (
            <span className="saip-agent-hint">
              이 PC에서 아직 한 번도 연결하지 않은 경우에만 필요합니다. 바탕화면 <strong>연결 코드</strong>를
              열어 코드를 입력하세요. (이후 자동 연결)
            </span>
          ) : null}
          {agentStarting ? (
            <span className="saip-agent-hint">
              이 PC에 Agent가 이미 설치돼 있으면 로그인 후 자동 실행을 잠시 기다리세요. 처음
              쓰는 PC라면 아래 Setup을 설치하세요.
            </span>
          ) : null}
          {!agentUp && !agentStarting ? (
            <span className="saip-agent-hint">
              아래 설치 안내로 Setup을 설치하거나, 이미 설치했다면 Agent 바로가기를 실행하세요.
            </span>
          ) : null}
        </div>
        {agentUp && !paired ? (
          <form className="saip-pair-form" onSubmit={submitPairing}>
            <input
              value={code}
              onChange={(event) => setCode(event.target.value.toUpperCase())}
              placeholder="연결 코드"
              maxLength={32}
              autoComplete="off"
              spellCheck={false}
              aria-label="연결 코드"
            />
            <button type="submit" disabled={busy || code.trim().length < 4}>
              {busy ? "연결 중…" : "연결"}
            </button>
          </form>
        ) : null}
        {error ? <p className="saip-pair-error">{error}</p> : null}
      </div>
      {showInstall ? <AgentInstallPanel installedVersion={version} /> : null}
      {paired && phase === "update_available" ? (
        <AgentInstallPanel installedVersion={version} />
      ) : null}
    </>
  );
}
