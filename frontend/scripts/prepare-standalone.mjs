import { cpSync, existsSync, mkdirSync } from "node:fs";
import { join } from "node:path";

const root = process.cwd();
const standalone = join(root, ".next", "standalone");
const standaloneNext = join(standalone, ".next");

if (!existsSync(standalone)) {
  console.error("[prepare-standalone] .next/standalone missing. Did next build succeed?");
  process.exit(1);
}

mkdirSync(standaloneNext, { recursive: true });

const staticSrc = join(root, ".next", "static");
const staticDest = join(standaloneNext, "static");
if (existsSync(staticSrc)) {
  cpSync(staticSrc, staticDest, { recursive: true });
  console.log("[prepare-standalone] copied .next/static");
}

const publicSrc = join(root, "public");
const publicDest = join(standalone, "public");
if (existsSync(publicSrc)) {
  cpSync(publicSrc, publicDest, { recursive: true });
  console.log("[prepare-standalone] copied public");
}

console.log("[prepare-standalone] ready:", join(standalone, "server.js"));
