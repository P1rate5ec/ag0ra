/**
 * Token storage. Tokens live in sessionStorage (cleared when the tab closes) rather than localStorage,
 * to limit exposure. Nothing here is logged.
 */
export interface Session {
  accessToken: string;
  /** "dev" = Bearer dev:<user_id>; "oidc" = Keycloak access token. */
  kind: "dev" | "oidc";
  userId: string;
  expiresAt?: number;
  idToken?: string;
}

const KEY = "agora.session";

export function getSession(): Session | null {
  if (typeof window === "undefined") return null;
  const raw = window.sessionStorage.getItem(KEY);
  if (!raw) return null;
  try {
    const s = JSON.parse(raw) as Session;
    if (s.expiresAt && s.expiresAt < Date.now()) {
      window.sessionStorage.removeItem(KEY);
      return null;
    }
    return s;
  } catch {
    return null;
  }
}

export function setSession(s: Session): void {
  window.sessionStorage.setItem(KEY, JSON.stringify(s));
}

export function clearSession(): void {
  if (typeof window !== "undefined") window.sessionStorage.removeItem(KEY);
}

/** Dev token: "u_1" or "u_1:moderator,admin" (the API's dev auth accepts roles after a colon). */
export function devSession(userId: string): Session {
  const clean = userId.trim().replace(/[^A-Za-z0-9_.,:-]/g, "");
  return { accessToken: `dev:${clean}`, kind: "dev", userId: clean.split(":")[0] ?? clean };
}

/** Roles carried by the token: dev "dev:<id>:<roles>" or Keycloak realm_access.roles. */
export function sessionRoles(s: Session | null): string[] {
  if (!s) return [];
  if (s.kind === "dev") return (s.accessToken.split(":")[2] ?? "").split(",").filter(Boolean);
  const part = s.accessToken.split(".")[1];
  if (!part) return [];
  try {
    const claims = JSON.parse(atob(part.replace(/-/g, "+").replace(/_/g, "/"))) as { realm_access?: { roles?: string[] } };
    return claims.realm_access?.roles ?? [];
  } catch {
    return [];
  }
}

export function authHeader(s: Session | null): Record<string, string> {
  return s ? { Authorization: `Bearer ${s.accessToken}` } : {};
}
