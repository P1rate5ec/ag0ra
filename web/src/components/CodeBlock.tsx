"use client";
import { Fragment, useEffect, useState } from "react";
import type { HLJSApi } from "highlight.js";
import { codeThemeAttrs, useCodePrefs } from "@/lib/codePrefs";
import "@/styles/code-themes.css";
import "@/styles/code-fonts.css";

/*
 * Code snippets in the member's chosen colour scheme and font (Settings > Code; default Agora Dusk + JetBrains Mono).
 * Highlighting uses highlight.js core (BSD-3-Clause) with a short list of languages, loaded lazily on the first code
 * block so it stays out of the main bundle; until it loads, the code shows as plain text. Input is always treated as
 * text: highlight.js escapes it and only adds <span class="hljs-*"> around tokens.
 */

const LANGS = {
  bash: () => import("highlight.js/lib/languages/bash"),
  cpp: () => import("highlight.js/lib/languages/cpp"),
  css: () => import("highlight.js/lib/languages/css"),
  diff: () => import("highlight.js/lib/languages/diff"),
  go: () => import("highlight.js/lib/languages/go"),
  java: () => import("highlight.js/lib/languages/java"),
  javascript: () => import("highlight.js/lib/languages/javascript"),
  json: () => import("highlight.js/lib/languages/json"),
  julia: () => import("highlight.js/lib/languages/julia"),
  latex: () => import("highlight.js/lib/languages/latex"),
  markdown: () => import("highlight.js/lib/languages/markdown"),
  python: () => import("highlight.js/lib/languages/python"),
  r: () => import("highlight.js/lib/languages/r"),
  rust: () => import("highlight.js/lib/languages/rust"),
  sql: () => import("highlight.js/lib/languages/sql"),
  typescript: () => import("highlight.js/lib/languages/typescript"),
  xml: () => import("highlight.js/lib/languages/xml"),
  yaml: () => import("highlight.js/lib/languages/yaml"),
} as const;

let loading: Promise<HLJSApi> | null = null;

/** Loads highlight.js core and the languages once; later calls share the same promise. */
export function loadHighlighter(): Promise<HLJSApi> {
  loading ??= (async () => {
    const hljs = (await import("highlight.js/lib/core")).default;
    const mods = await Promise.all(Object.entries(LANGS).map(async ([name, load]) => [name, (await load()).default] as const));
    for (const [name, lang] of mods) hljs.registerLanguage(name, lang);
    return hljs;
  })();
  return loading;
}

/** Highlighted HTML for `code` (escaped by highlight.js), or null for plain text. */
export function highlightToHtml(hljs: HLJSApi, code: string, language?: string): { html: string; language?: string } | null {
  const lang = language?.trim().toLowerCase();
  if (lang && ["text", "plain", "plaintext", "txt"].includes(lang)) return null;
  if (lang && hljs.getLanguage(lang)) {
    return { html: hljs.highlight(code, { language: lang, ignoreIllegals: true }).value, language: lang };
  }
  if (code.length > 20_000) return null; // auto-detection is costly on huge pastes
  const auto = hljs.highlightAuto(code, Object.keys(LANGS));
  return auto.relevance >= 5 ? { html: auto.value, language: auto.language } : null;
}

export function CodeBlock({ code, language, label }: { code: string; language?: string; label?: string }) {
  const prefs = useCodePrefs();
  const [html, setHtml] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    loadHighlighter().then((hljs) => { if (live) setHtml(highlightToHtml(hljs, code, language)?.html ?? null); })
      .catch(() => { /* plain text stays */ });
    return () => { live = false; };
  }, [code, language]);
  const attrs = codeThemeAttrs(prefs);
  return (
    <figure className="agora-code" {...attrs} aria-label={label ?? (language ? `${language} code` : "Code")}>
      {language && <figcaption className="agora-code__lang">{language}</figcaption>}
      <pre className="agora-code__pre" tabIndex={0}>
        {html !== null
          ? <code className="hljs" data-highlighted="yes" dangerouslySetInnerHTML={{ __html: html }} />
          : <code>{code}</code>}
      </pre>
    </figure>
  );
}

export function InlineCode({ children }: { children: string }) {
  const prefs = useCodePrefs();
  const attrs = codeThemeAttrs(prefs);
  return <span className="agora-code" {...attrs}><code className="agora-code-inline">{children}</code></span>;
}

type Part = { kind: "text"; text: string } | { kind: "block"; code: string; lang?: string };

/** Splits plain text on ``` fences (an optional language name after the opening fence). An unclosed fence stays text. */
export function splitFences(text: string): Part[] {
  const parts: Part[] = [];
  const re = /```([\w+#.-]*)[^\S\n]*\n([\s\S]*?)\n?```/g;
  let last = 0;
  for (let m = re.exec(text); m; m = re.exec(text)) {
    if (m.index > last) parts.push({ kind: "text", text: text.slice(last, m.index) });
    parts.push({ kind: "block", code: m[2] ?? "", lang: m[1] || undefined });
    last = m.index + m[0].length;
  }
  if (last < text.length) parts.push({ kind: "text", text: text.slice(last) });
  return parts;
}

function withInline(text: string) {
  return text.split(/(`[^`\n]+`)/g).map((seg, i) =>
    seg.length > 2 && seg.startsWith("`") && seg.endsWith("`")
      ? <InlineCode key={i}>{seg.slice(1, -1)}</InlineCode>
      : <Fragment key={i}>{seg}</Fragment>);
}

/** Plain text (a post, a message) with fenced code blocks and `inline code` shown as code. Never renders HTML. */
export function CodeText({ text, className }: { text: string; className?: string }) {
  return (
    <div className={className}>
      {splitFences(text).map((p, i) => p.kind === "block"
        ? <CodeBlock key={i} code={p.code} language={p.lang} />
        : <p key={i} style={{ whiteSpace: "pre-wrap", margin: "8px 0" }}>{withInline(p.text)}</p>)}
    </div>
  );
}
