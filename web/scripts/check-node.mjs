// Fails fast with a clear message when the Node runtime does not satisfy package.json "engines" (audit Kimi H9).
// The locked test toolchain needs it: vitest 5.1.2 (^22.12 || ^24 || >=26), jsdom 31.0.1 (^22.22.2 || ^24.15 || >=26),
// undici 8.14.1 (>=22.19). On an older Node the suite dies in worker start-up instead of running. Pinned: ../.nvmrc.
// Supports the range forms used there: "^x.y.z" and "||". No dependencies (runs before npm ci).
import { readFileSync } from "node:fs";

const pkg = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8"));
const range = pkg.engines?.node ?? "";
const parse = (v) => v.replace(/^v/, "").split(".").map((n) => Number.parseInt(n, 10) || 0);
const cmp = (a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2];
const have = parse(process.versions.node);

function satisfies(part) {
  const p = part.trim();
  if (p.startsWith("^")) {
    const want = parse(p.slice(1));
    return have[0] === want[0] && cmp(have, want) >= 0;
  }
  if (p.startsWith(">=")) return cmp(have, parse(p.slice(2))) >= 0;
  throw new Error(`check-node: unsupported range "${p}" in package.json engines`);
}

if (!range || !range.split("||").some(satisfies)) {
  const pinned = readFileSync(new URL("../.nvmrc", import.meta.url), "utf8").trim();
  console.error(`Node ${process.versions.node} is not supported here (needs ${range}). Use Node ${pinned}: ` +
    "`nvm use` in web/ (reads .nvmrc), or put /opt/node22/bin first on PATH.");
  process.exit(1);
}
