"""Local-only HTML page to show a one-time pairing code (no terminal)."""

from __future__ import annotations

PAIR_HTML = """<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>사입 입고 · 연결 코드</title>
  <style>
    :root { color-scheme: light; font-family: "Pretendard", "Noto Sans KR", system-ui, sans-serif; }
    body { margin: 0; min-height: 100vh; display: grid; place-items: center;
      background: linear-gradient(160deg, #0f172a, #1e293b 50%, #0b1220); color: #e2e8f0; }
    .card { width: min(420px, 92vw); background: rgba(15,23,42,.92); border: 1px solid rgba(148,163,184,.28);
      border-radius: 18px; padding: 28px 24px 22px; box-shadow: 0 24px 60px rgba(0,0,0,.35); }
    h1 { margin: 0 0 8px; font-size: 1.25rem; }
    p { margin: 0 0 14px; color: #94a3b8; font-size: .92rem; line-height: 1.5; }
    .code { font-size: 2.4rem; letter-spacing: .18em; font-weight: 700; text-align: center;
      padding: 18px 10px; margin: 12px 0 16px; border-radius: 12px; background: #020617;
      border: 1px solid #334155; color: #f8fafc; }
    .row { display: flex; gap: 8px; }
    button { flex: 1; border: 0; border-radius: 10px; padding: 12px 14px; font-weight: 700; cursor: pointer; }
    .primary { background: #4f46e5; color: white; }
    .ghost { background: rgba(148,163,184,.16); color: #e2e8f0; }
    .msg { min-height: 1.2em; margin-top: 12px; font-size: .85rem; color: #a5b4fc; }
    .err { color: #fca5a5; }
    a { color: #93c5fd; }
  </style>
</head>
<body>
  <main class="card">
    <h1>웹사이트 연결 코드</h1>
    <p>
      <a href="https://ocr-receiving.vercel.app" target="_blank" rel="noreferrer">ocr-receiving.vercel.app</a>
      에 이 코드를 입력하세요. 코드는 약 5분·1회만 유효합니다.
    </p>
    <div class="code" id="code">--------</div>
    <div class="row">
      <button class="primary" type="button" id="copy">복사</button>
      <button class="ghost" type="button" id="refresh">새 코드</button>
    </div>
    <p class="msg" id="msg">코드를 불러오는 중…</p>
  </main>
  <script>
    const codeEl = document.getElementById("code");
    const msgEl = document.getElementById("msg");
    async function loadCode() {
      msgEl.className = "msg";
      msgEl.textContent = "코드를 불러오는 중…";
      try {
        const res = await fetch("/api/agent/pairing/start", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.ok) {
          const err = (data && data.detail && data.detail.error) || data.error || "failed";
          throw new Error(err === "rate_limited" ? "잠시 후 다시 시도하세요 (요청 제한)." : "코드를 만들지 못했습니다.");
        }
        codeEl.textContent = data.code;
        const mins = Math.ceil((data.expires_in_sec || 300) / 60);
        msgEl.textContent = "유효 시간 약 " + mins + "분 · 사이트에 입력하세요.";
      } catch (e) {
        codeEl.textContent = "--------";
        msgEl.className = "msg err";
        msgEl.textContent = e && e.message ? e.message : "Agent가 실행 중인지 확인하세요.";
      }
    }
    document.getElementById("refresh").onclick = loadCode;
    document.getElementById("copy").onclick = async () => {
      const text = codeEl.textContent.trim();
      if (!text || text.includes("-")) return;
      try {
        await navigator.clipboard.writeText(text);
        msgEl.className = "msg";
        msgEl.textContent = "클립보드에 복사했습니다.";
      } catch {
        msgEl.className = "msg err";
        msgEl.textContent = "복사에 실패했습니다. 코드를 직접 선택해 복사하세요.";
      }
    };
    loadCode();
  </script>
</body>
</html>
"""
