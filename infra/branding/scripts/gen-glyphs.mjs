#!/usr/bin/env node
// Generates web/src/lib/glyphs.ts and mobile/lib/agora/glyphs.dart from infra/branding/glyphs.json.
// Usage (from the repo root): node infra/branding/scripts/gen-glyphs.mjs
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const src = JSON.parse(readFileSync(join(root, "infra/branding/glyphs.json"), "utf8"));
const { glyphs, routes, groups, status } = src;

// Sanity: one kanji per name, every pointer resolves.
const seen = new Map();
for (const [name, g] of Object.entries(glyphs)) {
  if ([...g.kanji].length !== 1) throw new Error(`${name}: kanji must be one character`);
  if (seen.has(g.kanji)) throw new Error(`${g.kanji} used by both ${seen.get(g.kanji)} and ${name}`);
  seen.set(g.kanji, name);
}
for (const [table, map] of Object.entries({ routes, groups, status })) {
  for (const [k, v] of Object.entries(map)) if (!glyphs[v]) throw new Error(`${table}.${k} -> unknown glyph ${v}`);
}

const HEAD = "GENERATED from infra/branding/glyphs.json by infra/branding/scripts/gen-glyphs.mjs. Do not edit by hand.";
const q = (s) => JSON.stringify(s);
const ts = `// ${HEAD}
/** Agora typographic icons: a kanji per meaning, set in the text colour (see components/Glyph.tsx). */
export const GLYPHS = {
${Object.entries(glyphs).map(([n, g]) => `  ${n}: { kanji: ${q(g.kanji)}, en: ${q(g.en)} },`).join("\n")}
} as const;

export type GlyphName = keyof typeof GLYPHS;

/** Route (nav item / tool page) to glyph. */
export const ROUTE_GLYPHS: Record<string, GlyphName> = {
${Object.entries(routes).map(([k, v]) => `  ${q(k)}: ${q(v)},`).join("\n")}
};

/** Tools nav group to glyph. */
export const GROUP_GLYPHS: Record<string, GlyphName> = {
${Object.entries(groups).map(([k, v]) => `  ${q(k)}: ${q(v)},`).join("\n")}
};

/** Status word (pending, accepted, ...) to glyph. */
export const STATUS_GLYPHS: Record<string, GlyphName> = {
${Object.entries(status).map(([k, v]) => `  ${q(k)}: ${q(v)},`).join("\n")}
};

/** Glyph for a path: the longest route that equals it or is a parent of it. */
export function glyphForPath(path: string): GlyphName | undefined {
  let best: string | undefined;
  for (const r of Object.keys(ROUTE_GLYPHS)) {
    if ((path === r || path.startsWith(\`\${r}/\`)) && (!best || r.length > best.length)) best = r;
  }
  return best ? ROUTE_GLYPHS[best] : undefined;
}

/** Glyph for a status word, if it is a known one. */
export function statusGlyph(s: unknown): GlyphName | undefined {
  return typeof s === "string" ? STATUS_GLYPHS[s.toLowerCase()] : undefined;
}
`;

const dq = (s) => `'${s.replace(/\\/g, "\\\\").replace(/'/g, "\\'")}'`;
const dart = `// ${HEAD}
// ignore_for_file: lines_longer_than_80_chars

/// One Agora typographic icon: a kanji and its English meaning.
class AgoraGlyphData {
  const AgoraGlyphData(this.kanji, this.en);
  final String kanji;
  final String en;
}

const Map<String, AgoraGlyphData> agoraGlyphs = {
${Object.entries(glyphs).map(([n, g]) => `  ${dq(n)}: AgoraGlyphData(${dq(g.kanji)}, ${dq(g.en)}),`).join("\n")}
};

const Map<String, String> agoraRouteGlyphs = {
${Object.entries(routes).map(([k, v]) => `  ${dq(k)}: ${dq(v)},`).join("\n")}
};

const Map<String, String> agoraGroupGlyphs = {
${Object.entries(groups).map(([k, v]) => `  ${dq(k)}: ${dq(v)},`).join("\n")}
};

const Map<String, String> agoraStatusGlyphs = {
${Object.entries(status).map(([k, v]) => `  ${dq(k)}: ${dq(v)},`).join("\n")}
};
`;

writeFileSync(join(root, "web/src/lib/glyphs.ts"), ts);
writeFileSync(join(root, "mobile/lib/agora/glyphs.dart"), dart);
console.log(`wrote ${Object.keys(glyphs).length} glyphs, ${Object.keys(routes).length} routes`);
