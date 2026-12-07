"use client";
import { useCallback, useSyncExternalStore } from "react";
import { Glyph } from "@/components/Glyph";
import { useT } from "@/lib/i18n";
import { A11Y_EVENT, A11Y_KEY, DEFAULT_A11Y, MOTIONS, TEXT_SIZES, readA11y, saveA11y, type A11yPrefs } from "./prefs";
import { OPEN_SHORTCUTS_EVENT } from "./Shortcuts";

function subscribe(onChange: () => void): () => void {
  const onStorage = (e: StorageEvent) => { if (e.key === null || e.key === A11Y_KEY) onChange(); };
  window.addEventListener(A11Y_EVENT, onChange);
  window.addEventListener("storage", onStorage);
  return () => {
    window.removeEventListener(A11Y_EVENT, onChange);
    window.removeEventListener("storage", onStorage);
  };
}
// The snapshot must be stable between calls, so cache by the raw stored string.
let cache: { raw: string | null; prefs: A11yPrefs } = { raw: null, prefs: DEFAULT_A11Y };
function snapshot(): A11yPrefs {
  let raw: string | null = null;
  try { raw = window.localStorage.getItem(A11Y_KEY); } catch { /* blocked: defaults */ }
  if (raw !== cache.raw) cache = { raw, prefs: readA11y(raw) };
  return cache.prefs;
}
const serverSnapshot = () => DEFAULT_A11Y;

/** Current accessibility preferences and a setter that saves and applies them. Any component may use it (e.g. a
 * composer reading `altReminder`). */
export function useA11yPrefs(): [A11yPrefs, (patch: Partial<A11yPrefs>) => void] {
  const prefs = useSyncExternalStore(subscribe, snapshot, serverSnapshot);
  const update = useCallback((patch: Partial<A11yPrefs>) => saveA11y({ ...snapshot(), ...patch }), []);
  return [prefs, update];
}

/** Settings card: text size, motion, contrast, link underlines, focus outlines, image description reminder. */
export function AccessibilitySection() {
  const t = useT();
  const [p, update] = useA11yPrefs();
  const check = (key: "contrast" | "underlineLinks" | "focusAlways" | "altReminder", label: string, hint?: string) => (
    <label className="check">
      <input type="checkbox" checked={p[key]} onChange={(e) => update({ [key]: e.target.checked })}
        aria-describedby={hint ? `a11y-${key}-hint` : undefined} />
      <span>{label}{hint && <><br /><span id={`a11y-${key}-hint`} className="small muted">{hint}</span></>}</span>
    </label>
  );
  return (
    <section id="accessibility" className="card stack" aria-labelledby="a11y-h">
      <h2 id="a11y-h" className="gh"><Glyph k="aid" />{t("a11y.title")}</h2>
      <p className="small muted">{t("a11y.intro")}</p>
      <fieldset className="stack">
        <legend>{t("a11y.textSize")}</legend>
        <div className="row">
          {TEXT_SIZES.map((s) => (
            <label key={s} className="check">
              <input type="radio" name="a11y-text-size" value={s} checked={p.textSize === s} onChange={() => update({ textSize: s })} />
              <span>{t(`a11y.size.${s}`)}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <div className="field">
        <label htmlFor="a11y-motion">{t("a11y.motion")}</label>
        <select id="a11y-motion" value={p.motion} onChange={(e) => update({ motion: e.target.value as A11yPrefs["motion"] })}>
          {MOTIONS.map((m) => <option key={m} value={m}>{t(`a11y.motion.${m}`)}</option>)}
        </select>
      </div>
      {check("contrast", t("a11y.contrast"))}
      {check("underlineLinks", t("a11y.underline"))}
      {check("focusAlways", t("a11y.focus"), t("a11y.focusHint"))}
      {check("altReminder", t("a11y.altReminder"), t("a11y.altReminderHint"))}
      <div className="row">
        <button type="button" className="btn btn-sm" onClick={() => window.dispatchEvent(new Event(OPEN_SHORTCUTS_EVENT))}>{t("a11y.showShortcuts")}</button>
        <button type="button" className="btn btn-sm btn-ghost" onClick={() => saveA11y(DEFAULT_A11Y)}>{t("a11y.reset")}</button>
      </div>
    </section>
  );
}
