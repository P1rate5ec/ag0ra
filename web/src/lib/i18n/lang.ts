/**
 * Interface language: English or Canadian French. The choice lives in localStorage ("agora.lang"); with no choice we
 * follow the browser (fr* -> fr, anything else -> en). No dependency, no server state. Safe to import from server
 * components (no React, window access is guarded).
 */
import { en, type MessageKey } from "./en";
import { fr } from "./fr";

export type Lang = "en" | "fr";
export type { MessageKey };
export const LANGS: { id: Lang; label: string }[] = [
  { id: "en", label: "English" },
  { id: "fr", label: "Français" },
];
export const LANG_KEY = "agora.lang";
/** Fired on window when the language changes in this tab ("storage" covers other tabs). */
export const LANG_EVENT = "agora:lang";
export const DICTS: Record<Lang, Record<MessageKey, string>> = { en, fr };

/** A stored choice wins; otherwise the browser language decides. */
export function pickLang(stored: string | null | undefined, browser: string | null | undefined): Lang {
  if (stored === "en" || stored === "fr") return stored;
  return (browser ?? "").toLowerCase().startsWith("fr") ? "fr" : "en";
}

export function currentLang(): Lang {
  if (typeof window === "undefined") return "en";
  let stored: string | null = null;
  try { stored = window.localStorage.getItem(LANG_KEY); } catch { /* storage blocked: follow the browser */ }
  return pickLang(stored, window.navigator?.language);
}

export function setLang(lang: Lang): void {
  try { window.localStorage.setItem(LANG_KEY, lang); } catch { /* storage blocked: still switch for this page */ }
  document.documentElement.lang = lang;
  window.dispatchEvent(new Event(LANG_EVENT));
}

/** For keys built at runtime (e.g. "nav." + href): true only when the dictionary has it. */
export function isMessageKey(key: string): key is MessageKey {
  return Object.prototype.hasOwnProperty.call(en, key);
}

export type Vars = Record<string, string | number>;

/** Looks up a key and fills {placeholders}; falls back to English, then to the key itself. */
export function translate(lang: Lang, key: MessageKey, vars?: Vars): string {
  const s = DICTS[lang][key] || en[key] || key;
  return vars ? s.replace(/\{(\w+)\}/g, (m, k: string) => (k in vars ? String(vars[k]) : m)) : s;
}

/** Inline script for the root layout: sets <html lang> before first paint. */
export const LANG_BOOT_SCRIPT = `try{var l=localStorage.getItem("${LANG_KEY}");if(l!=="en"&&l!=="fr")l=String(navigator.language||"").toLowerCase().indexOf("fr")===0?"fr":"en";document.documentElement.lang=l}catch(e){}`;
