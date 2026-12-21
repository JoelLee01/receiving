/**
 * Dual-port (18000 preferred / 8000 fallback) unit + live probe checks.
 * Run: node frontend/scripts/test-dual-port.mjs
 * Does not stop any Agent process.
 */
import { createServer } from "node:http";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const PREFERRED = 18000;
const LEGACY = 8000;
const __dirname = dirname(fileURLToPath(import.meta.url));
const apiTsPath = join(__dirname, "..", "src", "lib", "api.ts");

let failed = 0;
function assert(cond, name) {
  if (cond) console.log(`PASS ${name}`);
  else {
    console.log(`FAIL ${name}`);
    failed++;
  }
}

function pickPreferredAgentBase(probe) {
  if (probe.preferredOk) {
    return { base: probe.preferredBase, activePort: PREFERRED };
  }
  if (probe.legacyOk) {
    return { base: probe.legacyBase, activePort: LEGACY };
  }
  return { base: null, activePort: null };
}

function getAgentApiCandidateBases(hostname, protocol = "http:") {
  const PRIVATE_LAN_RE =
    /^(192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3})$/;
  const isLoopback = hostname === "localhost" || hostname === "127.0.0.1";
  const isPrivateLan = PRIVATE_LAN_RE.test(hostname);
  const isOps = hostname === "ocr-receiving.vercel.app";

  if (isPrivateLan) {
    return [`${protocol}//${hostname}:${PREFERRED}`, `${protocol}//${hostname}:${LEGACY}`];
  }
  if (isOps) {
    return [`http://127.0.0.1:${PREFERRED}`, `http://127.0.0.1:${LEGACY}`];
  }
  if (hostname.endsWith(".vercel.app")) return [];
  if (isLoopback) {
    return [`http://127.0.0.1:${PREFERRED}`, `http://127.0.0.1:${LEGACY}`];
  }
  return [];
}

function isAgentApiUrl(url) {
  try {
    const parsed = new URL(url);
    const hostOk =
      parsed.hostname === "127.0.0.1" ||
      parsed.hostname === "localhost" ||
      /^(192\.168\.|10\.|172\.(1[6-9]|2\d|3[0-1])\.)/.test(parsed.hostname);
    if (!hostOk) return false;
    const port = Number(parsed.port || (parsed.protocol === "https:" ? 443 : 80));
    return port === PREFERRED || port === LEGACY;
  } catch {
    return false;
  }
}

console.log("==== static source checks ====");
const apiTs = readFileSync(apiTsPath, "utf8");
assert(apiTs.includes(`AGENT_API_PORT_PREFERRED = ${PREFERRED}`), "api.ts preferred port 18000");
assert(apiTs.includes(`AGENT_API_PORT_LEGACY = ${LEGACY}`), "api.ts legacy port 8000");
assert(apiTs.includes("pickPreferredAgentBase"), "api.ts exports pickPreferredAgentBase");
assert(apiTs.includes("resolveApiBase"), "api.ts exports resolveApiBase");
assert(apiTs.includes("isAgentApiUrl"), "api.ts auth uses isAgentApiUrl");
assert(
  /127\.0\.0\.1:\$\{AGENT_API_PORT_PREFERRED\}/.test(apiTs) || /127\.0\.0\.1:18000/.test(apiTs),
  "api.ts builds 127.0.0.1:18000 preferred",
);
assert(
  /127\.0\.0\.1:\$\{AGENT_API_PORT_LEGACY\}/.test(apiTs) || /127\.0\.0\.1:8000/.test(apiTs),
  "api.ts builds 127.0.0.1:8000 fallback",
);
assert(
  apiTs.includes("신규 포트") && apiTs.includes("구버전 포트"),
  "api.ts distinguishes both ports in help text",
);

console.log("==== pick preferred ====");
{
  const both = pickPreferredAgentBase({
    preferredBase: `http://127.0.0.1:${PREFERRED}`,
    legacyBase: `http://127.0.0.1:${LEGACY}`,
    preferredOk: true,
    legacyOk: true,
  });
  assert(both.base === `http://127.0.0.1:${PREFERRED}`, "both ok → 18000");
  assert(both.activePort === PREFERRED, "both ok → activePort 18000");
}
{
  const legacyOnly = pickPreferredAgentBase({
    preferredBase: `http://127.0.0.1:${PREFERRED}`,
    legacyBase: `http://127.0.0.1:${LEGACY}`,
    preferredOk: false,
    legacyOk: true,
  });
  assert(legacyOnly.base === `http://127.0.0.1:${LEGACY}`, "legacy only → 8000");
  assert(legacyOnly.activePort === LEGACY, "legacy only → activePort 8000");
}
{
  const none = pickPreferredAgentBase({
    preferredBase: `http://127.0.0.1:${PREFERRED}`,
    legacyBase: `http://127.0.0.1:${LEGACY}`,
    preferredOk: false,
    legacyOk: false,
  });
  assert(none.base === null && none.activePort === null, "both down → null");
}

console.log("==== candidate bases ====");
{
  const ops = getAgentApiCandidateBases("ocr-receiving.vercel.app", "https:");
  assert(
    ops[0] === `http://127.0.0.1:${PREFERRED}` && ops[1] === `http://127.0.0.1:${LEGACY}`,
    "Vercel ops → 18000 then 8000 loopback",
  );
  const lan = getAgentApiCandidateBases("192.168.1.10", "http:");
  assert(
    lan[0] === `http://192.168.1.10:${PREFERRED}` && lan[1] === `http://192.168.1.10:${LEGACY}`,
    "LAN → 18000 then 8000 same host",
  );
  const preview = getAgentApiCandidateBases("ocr-receiving-git-foo.vercel.app", "https:");
  assert(preview.length === 0, "preview vercel.app → no agent attach");
  assert(isAgentApiUrl(`http://127.0.0.1:${PREFERRED}/health`), "isAgentApiUrl 18000");
  assert(isAgentApiUrl(`http://127.0.0.1:${LEGACY}/api/x`), "isAgentApiUrl 8000");
  assert(!isAgentApiUrl("http://127.0.0.1:3000/"), "isAgentApiUrl rejects 3000");
}

async function probe(url, timeoutMs = 1200) {
  const ac = new AbortController();
  const t = setTimeout(() => ac.abort(), timeoutMs);
  try {
    const res = await fetch(url, { signal: ac.signal });
    return res.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(t);
  }
}

async function listenHealth(port) {
  const server = createServer((req, res) => {
    if (req.url === "/health") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ status: "ok" }));
      return;
    }
    res.writeHead(404);
    res.end();
  });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, "127.0.0.1", resolve);
  });
  return server;
}

console.log("==== simulated dual-port probe ====");
{
  // Use ephemeral ports that mirror preference logic (not 18000/8000) to avoid touching prod.
  const simPreferred = 28001;
  const simLegacy = 28002;
  let preferredServer = null;
  let legacyServer = null;
  try {
    preferredServer = await listenHealth(simPreferred);
    legacyServer = await listenHealth(simLegacy);
    const preferredOk = await probe(`http://127.0.0.1:${simPreferred}/health`);
    const legacyOk = await probe(`http://127.0.0.1:${simLegacy}/health`);
    const picked = pickPreferredAgentBase({
      preferredBase: `http://127.0.0.1:${simPreferred}`,
      legacyBase: `http://127.0.0.1:${simLegacy}`,
      preferredOk,
      legacyOk,
    });
    assert(preferredOk && legacyOk, "sim both health ok");
    assert(picked.activePort === PREFERRED || picked.base?.endsWith(`:${simPreferred}`), "sim both → preferred base");
  } finally {
    preferredServer?.close();
    legacyServer?.close();
  }
}

{
  const simPreferred = 28003;
  const simLegacy = 28004;
  let legacyServer = null;
  try {
    legacyServer = await listenHealth(simLegacy);
    const preferredOk = await probe(`http://127.0.0.1:${simPreferred}/health`);
    const legacyOk = await probe(`http://127.0.0.1:${simLegacy}/health`);
    const picked = pickPreferredAgentBase({
      preferredBase: `http://127.0.0.1:${simPreferred}`,
      legacyBase: `http://127.0.0.1:${simLegacy}`,
      preferredOk,
      legacyOk,
    });
    assert(!preferredOk && legacyOk, "sim preferred down / legacy up");
    assert(picked.base === `http://127.0.0.1:${simLegacy}`, "sim fallback to legacy");
    assert(picked.activePort === LEGACY, "sim fallback activePort=8000 constant");
  } finally {
    legacyServer?.close();
  }
}

console.log("==== live Agent ports (read-only) ====");
const livePreferred = await probe(`http://127.0.0.1:${PREFERRED}/health`);
const liveLegacy = await probe(`http://127.0.0.1:${LEGACY}/health`);
const livePick = pickPreferredAgentBase({
  preferredBase: `http://127.0.0.1:${PREFERRED}`,
  legacyBase: `http://127.0.0.1:${LEGACY}`,
  preferredOk: livePreferred,
  legacyOk: liveLegacy,
});
console.log(
  `live :${PREFERRED}=${livePreferred} :${LEGACY}=${liveLegacy} → selected=${livePick.base || "(none)"}`,
);
assert(
  !(livePreferred && liveLegacy) || livePick.activePort === PREFERRED,
  "live both up → would select 18000",
);
assert(
  !(!livePreferred && liveLegacy) || livePick.activePort === LEGACY,
  "live only 8000 → would select 8000",
);
assert(
  !(!livePreferred && !liveLegacy) || livePick.base === null,
  "live both down → null (informational)",
);

if (failed > 0) {
  console.error(`\n${failed} failed`);
  process.exit(1);
}
console.log("\nAll dual-port checks passed.");
