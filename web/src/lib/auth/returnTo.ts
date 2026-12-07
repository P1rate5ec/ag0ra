/** Remember where a signed-out member was going (for example the "Connect your AI" consent screen), so sign-in can
 * send them back. Same-site paths only. */
const KEY = "agora.returnTo";

function safe(path: string | null): string | null {
  return path && path.startsWith("/") && !path.startsWith("//") && !path.startsWith("/\\") ? path : null;
}

export function saveReturnTo(path: string): void {
  if (typeof window !== "undefined" && safe(path)) window.sessionStorage.setItem(KEY, path);
}

/** The saved path (once), or the fallback. */
export function takeReturnTo(fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const p = safe(window.sessionStorage.getItem(KEY));
  window.sessionStorage.removeItem(KEY);
  return p ?? fallback;
}
