/**
 * Accessibility preferences, kept on this device (localStorage "agora.a11y") and applied as data attributes on <html>.
 * The root layout runs A11Y_BOOT_SCRIPT before first paint so a stored choice never flashes; globals.css holds the
 * rules for each attribute. No React here, so the server layout can import the script.
 */
export type TextSize = "default" | "large" | "larger" | "largest";
export type Motion = "system" | "reduce" | "allow";
export interface A11yPrefs {
  textSize: TextSize;
  /** "system" follows prefers-reduced-motion. */
  motion: Motion;
  contrast: boolean;
  underlineLinks: boolean;
  focusAlways: boolean;
  /** Composers with image upload nudge for a description when it is empty. */
  altReminder: boolean;
}

export const A11Y_KEY = "agora.a11y";
export const A11Y_EVENT = "agora:a11y";
export const TEXT_SIZES: TextSize[] = ["default", "large", "larger", "largest"];
export const MOTIONS: Motion[] = ["system", "reduce", "allow"];
export const DEFAULT_A11Y: A11yPrefs = {
  textSize: "default", motion: "system", contrast: false, underlineLinks: false, focusAlways: false, altReminder: true,
};

/** Parses a stored value; anything missing or unknown falls back to the default. */
export function readA11y(raw: string | null | undefined): A11yPrefs {
  let v: Record<string, unknown> = {};
  try {
    const parsed: unknown = raw ? JSON.parse(raw) : {};
    if (parsed && typeof parsed === "object") v = parsed as Record<string, unknown>;
  } catch { /* corrupt value: defaults */ }
  const bool = (k: keyof A11yPrefs) => (typeof v[k] === "boolean" ? (v[k] as boolean) : (DEFAULT_A11Y[k] as boolean));
  return {
    textSize: TEXT_SIZES.includes(v.textSize as TextSize) ? (v.textSize as TextSize) : DEFAULT_A11Y.textSize,
    motion: MOTIONS.includes(v.motion as Motion) ? (v.motion as Motion) : DEFAULT_A11Y.motion,
    contrast: bool("contrast"),
    underlineLinks: bool("underlineLinks"),
    focusAlways: bool("focusAlways"),
    altReminder: bool("altReminder"),
  };
}

export function loadA11y(): A11yPrefs {
  if (typeof window === "undefined") return DEFAULT_A11Y;
  try { return readA11y(window.localStorage.getItem(A11Y_KEY)); } catch { return DEFAULT_A11Y; }
}

/** Sets or clears the <html> data attributes. Keep in step with A11Y_BOOT_SCRIPT. */
export function applyA11y(p: A11yPrefs, root: HTMLElement = document.documentElement): void {
  const set = (name: string, value: string | null) => (value ? root.setAttribute(name, value) : root.removeAttribute(name));
  set("data-text-size", p.textSize === "default" ? null : p.textSize);
  set("data-motion", p.motion === "system" ? null : p.motion);
  set("data-contrast", p.contrast ? "more" : null);
  set("data-underline-links", p.underlineLinks ? "on" : null);
  set("data-focus-always", p.focusAlways ? "on" : null);
}

export function saveA11y(p: A11yPrefs): void {
  try { window.localStorage.setItem(A11Y_KEY, JSON.stringify(p)); } catch { /* storage blocked: applies to this page */ }
  applyA11y(p);
  window.dispatchEvent(new Event(A11Y_EVENT));
}

/** For composers: should we nudge for an image description? */
export function altReminderOn(): boolean {
  return loadA11y().altReminder;
}

/** Inline script for the root layout (before first paint). Mirrors readA11y + applyA11y in plain ES5. */
export const A11Y_BOOT_SCRIPT = `try{var a=JSON.parse(localStorage.getItem("${A11Y_KEY}")||"{}")||{},r=document.documentElement;`
  + `if(["large","larger","largest"].indexOf(a.textSize)>=0)r.setAttribute("data-text-size",a.textSize);`
  + `if(a.motion==="reduce"||a.motion==="allow")r.setAttribute("data-motion",a.motion);`
  + `if(a.contrast===true)r.setAttribute("data-contrast","more");`
  + `if(a.underlineLinks===true)r.setAttribute("data-underline-links","on");`
  + `if(a.focusAlways===true)r.setAttribute("data-focus-always","on")}catch(e){}`;
