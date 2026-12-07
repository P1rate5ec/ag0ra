/**
 * Minimal typed HTTP layer for the Agora API (/v1). In mock mode (NEXT_PUBLIC_API_MOCK=1) requests are served
 * by the in-memory mock router instead of the network, so every screen renders without a backend.
 */
import { config } from "@/lib/config";
import { authHeader, getSession } from "@/lib/auth/session";
import { mockHandle } from "./mock/router";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public detail?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type Query = Record<string, string | number | boolean | undefined>;
export interface RequestOpts {
  query?: Query;
  body?: unknown;
  /** Override the base URL (used for Mastodon). Path is then used as-is. */
  baseUrl?: string;
}

let mockOverride: boolean | null = null;
/** Tests can force mock mode on or off. */
export function setMockMode(v: boolean | null): void {
  mockOverride = v;
}
export function isMock(): boolean {
  return mockOverride ?? config.mock;
}

export function buildUrl(path: string, query?: Query, baseUrl?: string): string {
  const base = baseUrl ?? `${config.apiUrl}/v1`;
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(query ?? {})) if (v !== undefined) qs.set(k, String(v));
  const s = qs.toString();
  return `${base}${path}${s ? `?${s}` : ""}`;
}

export async function request<T>(method: string, path: string, opts: RequestOpts = {}): Promise<T> {
  if (isMock()) return mockHandle<T>(method, path, opts.body, opts.query);
  const headers: Record<string, string> = { Accept: "application/json", ...authHeader(getSession()) };
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(buildUrl(path, opts.query, opts.baseUrl), {
      method,
      headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });
  } catch {
    // The browser's own "Failed to fetch" tells a member nothing.
    throw new ApiError(0, "Could not reach Agora. Check your connection and try again.");
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  const data: unknown = text ? safeJson(text) : undefined;
  if (!res.ok) {
    const detail = (data as { detail?: unknown } | undefined)?.detail;
    // Bodies without `detail` (e.g. a 402 with a checkout) are passed through as the error detail.
    throw new ApiError(res.status, errorMessage(res.status, detail), detail ?? data);
  }
  return data as T;
}

/** A sentence a member can act on: FastAPI's string detail as is, its 422 list as "Field: problem", else by status. */
export function errorMessage(status: number, detail: unknown): string {
  if (typeof detail === "string" && detail) return detail;
  if (Array.isArray(detail) && detail.length) {
    const parts = detail.slice(0, 3).map((d) => {
      const o = (d ?? {}) as { loc?: unknown[]; msg?: string };
      const field = (o.loc ?? []).filter((x) => x !== "body" && x !== "query" && typeof x === "string").pop();
      const name = typeof field === "string" ? field.replace(/_/g, " ") : "";
      const msg = (o.msg ?? "is not valid").replace(/^Value error, /, "");
      return name ? `${name[0]!.toUpperCase()}${name.slice(1)}: ${msg.charAt(0).toLowerCase()}${msg.slice(1)}` : msg;
    });
    return parts.join(". ");
  }
  if (status === 401) return "Your session has ended. Sign in again.";
  if (status === 403) return "You do not have access to this.";
  if (status === 404) return "Not found.";
  if (status === 409) return "This changed in the meantime. Reload and try again.";
  if (status === 429) return "Too many tries. Wait a moment and try again.";
  if (status >= 500) return "Agora had a problem on its side. Try again in a moment.";
  return `Request failed (${status})`;
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

export const http = {
  get: <T>(path: string, query?: Query, baseUrl?: string) => request<T>("GET", path, { query, baseUrl }),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, { body }),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, { body }),
  patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, { body }),
  del: <T>(path: string) => request<T>("DELETE", path),
};
