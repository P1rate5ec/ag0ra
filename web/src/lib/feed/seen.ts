// Which For you posts this browser tab has already shown. Kept in sessionStorage only (gone when the tab closes),
// sent with the next For you request so those posts rank lower, and never stored by the server.
const KEY = "agora.forYou.seen";
const MAX = 300;

export function readSeen(): string[] {
  if (typeof window === "undefined") return [];
  try {
    const v: unknown = JSON.parse(window.sessionStorage.getItem(KEY) ?? "[]");
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string").slice(-MAX) : [];
  } catch {
    return [];
  }
}

export function markSeen(id: string): void {
  if (typeof window === "undefined") return;
  try {
    const cur = readSeen().filter((x) => x !== id);
    cur.push(id);
    window.sessionStorage.setItem(KEY, JSON.stringify(cur.slice(-MAX)));
  } catch {
    // storage full or blocked: seen-tracking is a nicety, never an error
  }
}

export function clearSeen(): void {
  if (typeof window === "undefined") return;
  try { window.sessionStorage.removeItem(KEY); } catch { /* nothing to clear */ }
}
