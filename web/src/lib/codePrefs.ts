"use client";
import { useSyncExternalStore } from "react";

/**
 * A member's code colour scheme and code font. Stored only in this browser (localStorage), applied per code block as
 * data-code-theme and --agora-code-font (see components/CodeBlock.tsx, styles/code-themes.css). No backend involved.
 * Scheme colours come from infra/branding/code-themes/*.json (regenerate with build.py).
 */
export const CODE_SCHEMES = [
  { id: "agora-dusk-auto", label: "Agora Dusk (matches site theme)", appearance: "auto" },
  { id: "agora-dusk", label: "Agora Dusk, dark", appearance: "dark" },
  { id: "agora-dusk-light", label: "Agora Dusk, light", appearance: "light" },
  { id: "tokyo-night", label: "Tokyo Night", appearance: "dark" },
  { id: "catppuccin-mocha", label: "Catppuccin Mocha", appearance: "dark" },
  { id: "gruvbox-dark", label: "Gruvbox Dark", appearance: "dark" },
  { id: "solarized-light", label: "Solarized Light", appearance: "light" },
] as const;

export const CODE_FONTS = [
  { id: "jetbrains-mono", label: "JetBrains Mono", stack: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace' },
  { id: "fira-code", label: "Fira Code", stack: '"Fira Code", "JetBrains Mono", ui-monospace, monospace' },
  { id: "ibm-plex-mono", label: "IBM Plex Mono", stack: '"IBM Plex Mono", "JetBrains Mono", ui-monospace, monospace' },
  { id: "system", label: "System monospace", stack: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" },
] as const;

export type CodeSchemeId = (typeof CODE_SCHEMES)[number]["id"];
export type CodeFontId = (typeof CODE_FONTS)[number]["id"];
export type CodePrefs = { scheme: CodeSchemeId; font: CodeFontId };

export const DEFAULT_CODE_PREFS: CodePrefs = { scheme: "agora-dusk-auto", font: "jetbrains-mono" };
const KEY = "agora.code";
const EVENT = "agora:code-prefs";

const isScheme = (v: unknown): v is CodeSchemeId => CODE_SCHEMES.some((s) => s.id === v);
const isFont = (v: unknown): v is CodeFontId => CODE_FONTS.some((f) => f.id === v);

let cachedRaw: string | null | undefined;
let cached: CodePrefs = DEFAULT_CODE_PREFS;

/** Reads the saved prefs; anything missing or unknown falls back to the default (Dusk + JetBrains Mono). */
export function getCodePrefs(): CodePrefs {
  if (typeof window === "undefined") return DEFAULT_CODE_PREFS;
  let raw: string | null = null;
  try { raw = window.localStorage.getItem(KEY); } catch { /* storage blocked: use defaults */ }
  if (raw === cachedRaw) return cached;
  cachedRaw = raw;
  let parsed: Partial<Record<keyof CodePrefs, unknown>> = {};
  try { parsed = raw ? (JSON.parse(raw) as typeof parsed) : {}; } catch { parsed = {}; }
  cached = {
    scheme: isScheme(parsed.scheme) ? parsed.scheme : DEFAULT_CODE_PREFS.scheme,
    font: isFont(parsed.font) ? parsed.font : DEFAULT_CODE_PREFS.font,
  };
  return cached;
}

export function setCodePrefs(next: Partial<CodePrefs>): CodePrefs {
  const merged = { ...getCodePrefs(), ...next };
  try { window.localStorage.setItem(KEY, JSON.stringify(merged)); } catch { /* storage blocked: session only */ }
  window.dispatchEvent(new Event(EVENT));
  return merged;
}

function subscribe(cb: () => void): () => void {
  const onStorage = (e: StorageEvent) => { if (e.key === null || e.key === KEY) cb(); };
  window.addEventListener(EVENT, cb);
  window.addEventListener("storage", onStorage);
  return () => { window.removeEventListener(EVENT, cb); window.removeEventListener("storage", onStorage); };
}

/** Live prefs: every code block re-renders when the member changes them (also across tabs). */
export function useCodePrefs(): CodePrefs {
  return useSyncExternalStore(subscribe, getCodePrefs, () => DEFAULT_CODE_PREFS);
}

export function codeFontStack(id: CodeFontId): string {
  return CODE_FONTS.find((f) => f.id === id)?.stack ?? CODE_FONTS[0].stack;
}

/** Attributes for an element that should wear the member's code look. "agora-dusk-auto" sets no attribute. */
export function codeThemeAttrs(p: CodePrefs): { "data-code-theme"?: string; style: Record<string, string> } {
  return {
    ...(p.scheme === "agora-dusk-auto" ? {} : { "data-code-theme": p.scheme }),
    style: { "--agora-code-font": codeFontStack(p.font) },
  };
}
