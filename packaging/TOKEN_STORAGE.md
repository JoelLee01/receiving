# Local Agent token storage (Vercel ↔ 127.0.0.1)

## Why not HttpOnly cookies alone

The operations UI is served from `https://ocr-receiving.vercel.app`.
The Local OCR Agent listens on `http://127.0.0.1:18000`.

An HttpOnly cookie set by the agent would be scoped to `127.0.0.1` and is
**not** sent automatically on credentialed cross-origin requests from Vercel
without a shared-site cookie architecture that loopback cannot provide.

## Storage layers (v0.2.1+)

1. **Agent disk (`backend/storage/agent/pairing.json`)**  
   SHA-256 hashes only (`token_hash`, pairing code hash). Plaintext never written.

2. **Windows Credential Manager**  
   Target: `DongdaemunReceiving/AgentBearer` (Generic, current Windows user).  
   Written on successful `POST /api/agent/pairing/confirm`, deleted on revoke.  
   Used so this PC can rehydrate the bearer after browser cache clear.

3. **Browser `localStorage` key `saip.agentToken`**  
   Session convenience cache on the Vercel origin. Attached as
   `Authorization: Bearer …` on agent API calls.

## Session restore

`POST /api/agent/session/restore` (no Bearer):

- Requires `Origin: https://ocr-receiving.vercel.app`
- Requires loopback `Host` (`127.0.0.1:18000` / `localhost:18000`)
- Reads Credential Manager, verifies against `token_hash`, returns plaintext once
- Rate-limited with the same pairing failure lockout

Frontend flow: if Agent reports `paired` and localStorage is empty → restore →
cache token → use normally. Pairing code UI only when the PC was never paired
or the PC token was revoked/missing.

## Risks

- XSS on the Vercel origin could read the browser-cached token.
- Same Windows user malware could read Credential Manager.
- Shared/untrusted browser profiles should revoke pairing after use.

## Mitigations

- Agent rejects non-exact Origin `https://ocr-receiving.vercel.app` for protected APIs.
- Host header allowlist (loopback only in `local` mode; restore always loopback).
- Token hash on disk; plaintext never logged.
- One-time pairing codes with TTL, single use, and rate limiting.
- Users can revoke via agent APIs / re-pair with a new code.

## Alternatives considered

- Browser extension / native host messaging — heavier install, not chosen for A안.
- Local HTTPS reverse proxy with shared cookie — adds cert install complexity; deferred unless Chrome/Edge blocks loopback.
- Windows Service for autostart — rejected; Task Scheduler AtLogOn keeps the same
  interactive user as Credential Manager (`SaipReceiving-LocalApi`).
