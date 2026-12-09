/** Remember where a signed-out member was going (for example the "Connect your AI" consent screen), so sign-in can
 * send them back. Same-site paths only.
 *
 * The path can carry a secret (a `/join/<signed invite token>` link, review R10), so it is kept only as long as a
 * sign-in takes: it is read once (`takeReturnTo` removes it) and ignored, and removed, after RETURN_TO_TTL_MS. */
const KEY = "agora.returnTo";
export const RETURN_TO_TTL_MS = 30 * 60_000;

function safe(path: string | null | undefined): string | null {
  return path && path.startsWith("/") && !path.startsWith("//") && !path.startsWith("/\\") ? path : null;
}

export function saveReturnTo(path: string): void {
  if (typeof window !== "undefined" && safe(path)) {
    window.sessionStorage.setItem(KEY, JSON.stringify({ p: path, t: Date.now() }));
  }
}

function read(now: number): string | null {
  const raw = window.sessionStorage.getItem(KEY);
  if (!raw) return null;
  try {
    const v = JSON.parse(raw) as { p?: unknown; t?: unknown };
    if (typeof v.p !== "string" || typeof v.t !== "number" || now - v.t > RETURN_TO_TTL_MS || v.t > now + 60_000) return null;
    return safe(v.p);
  } catch {
    return null; // an older plain-string entry (or garbage): dropped
  }
}

/** The saved path (once), or the fallback. */
export function takeReturnTo(fallback: string, now = Date.now()): string {
  if (typeof window === "undefined") return fallback;
  const p = read(now);
  window.sessionStorage.removeItem(KEY);
  return p ?? fallback;
}
