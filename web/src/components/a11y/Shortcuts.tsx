"use client";
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useT } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n";

/** Dispatch to open the shortcuts list from anywhere (e.g. the Settings accessibility card). */
export const OPEN_SHORTCUTS_EVENT = "agora:open-shortcuts";
/** "/" fires this; the search box listens and focuses itself. */
export const FOCUS_SEARCH_EVENT = "agora:focus-search";
/** "g" then one of these keys. */
export const GO_KEYS: Record<string, { href: string; label: MessageKey }> = {
  h: { href: "/home", label: "sc.home" },
  n: { href: "/notifications", label: "sc.notifications" },
  s: { href: "/settings", label: "sc.settings" },
  c: { href: "/chats", label: "sc.chats" },
};
const CHORD_MS = 1500;
const NOT_TEXT = new Set(["checkbox", "radio", "button", "submit", "reset", "range", "color", "file", "image"]);

/** True when a key press belongs to a text field (or other control that reads keys), so shortcuts must stay out. */
export function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  const tag = target.tagName;
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (tag === "INPUT") return !NOT_TEXT.has((target as HTMLInputElement).type);
  return !!target.closest('[contenteditable="true"], [role="textbox"], [role="combobox"], [role="searchbox"]');
}

/** Global keyboard shortcuts plus the "?" list. Mounted once in AppShell. */
export function Shortcuts() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const chord = useRef(0);

  useEffect(() => {
    const onOpen = () => setOpen(true);
    function onKey(e: KeyboardEvent) {
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
      if (isTyping(e.target)) return;
      if (document.querySelector('[data-shortcuts-dialog="open"]')) return; // the dialog handles its own keys
      const pending = chord.current && Date.now() - chord.current < CHORD_MS;
      chord.current = 0;
      if (pending && GO_KEYS[e.key.toLowerCase()]) {
        e.preventDefault();
        router.push(GO_KEYS[e.key.toLowerCase()]!.href);
      } else if (e.key === "/") {
        e.preventDefault();
        window.dispatchEvent(new Event(FOCUS_SEARCH_EVENT));
      } else if (e.key === "?") {
        e.preventDefault();
        setOpen(true);
      } else if (e.key === "g" || e.key === "G") {
        chord.current = Date.now();
      }
    }
    window.addEventListener("keydown", onKey);
    window.addEventListener(OPEN_SHORTCUTS_EVENT, onOpen);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener(OPEN_SHORTCUTS_EVENT, onOpen);
    };
  }, [router]);

  return open ? <ShortcutsDialog onClose={() => setOpen(false)} /> : null;
}

/** An in-page modal (not a browser pop-up): focus moves in, Tab stays in, Escape or Close returns focus. */
export function ShortcutsDialog({ onClose }: { onClose: () => void }) {
  const t = useT();
  const box = useRef<HTMLDivElement>(null);
  const closeBtn = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    closeBtn.current?.focus();
    return () => { before?.focus?.(); };
  }, []);

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "Escape") {
      e.preventDefault();
      onClose();
    } else if (e.key === "Tab") {
      const items = box.current?.querySelectorAll<HTMLElement>("button, [href], [tabindex]:not([tabindex='-1'])");
      if (!items || items.length === 0) return;
      const first = items[0]!;
      const last = items[items.length - 1]!;
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
  }

  const rows: { keys: string[]; label: MessageKey }[] = [
    { keys: ["/"], label: "sc.search" },
    { keys: ["?"], label: "sc.help" },
    ...Object.entries(GO_KEYS).map(([k, v]) => ({ keys: ["g", k], label: v.label })),
  ];
  return (
    <div className="a11y-backdrop" onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div ref={box} className="a11y-dialog card stack" role="dialog" aria-modal="true" aria-labelledby="sc-h"
        aria-describedby="sc-intro" data-shortcuts-dialog="open" onKeyDown={onKeyDown}>
        <div className="spread">
          <h2 id="sc-h" className="flush">{t("sc.title")}</h2>
          <button ref={closeBtn} type="button" className="btn btn-sm" onClick={onClose}>{t("sc.close")}</button>
        </div>
        <p id="sc-intro" className="small muted">{t("sc.intro")}</p>
        <dl className="kv">
          {rows.map((r) => (
            <div key={r.label}>
              <dt>{r.keys.map((k, i) => (
                <span key={k}>{i > 0 && <span className="small"> {t("sc.then")} </span>}<kbd>{k}</kbd></span>
              ))}</dt>
              <dd>{t(r.label)}</dd>
            </div>
          ))}
        </dl>
      </div>
    </div>
  );
}
