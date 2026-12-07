// Generic client for registry-driven feature screens (src/lib/features.ts). Paths are relative to /v1.
import { ApiError, request } from "./http";
import type { Field } from "../features";

export type Item = Record<string, unknown> & { id?: string };

/** Fill `{name}` placeholders; values are URL-encoded. Throws if one is missing. */
export function fillPath(path: string, vars: Record<string, string | undefined>): string {
  return path.replace(/\{(\w+)\}/g, (_m, k: string) => {
    const v = vars[k];
    if (v === undefined || v === "") throw new Error(`Missing ${k}`);
    return encodeURIComponent(v);
  });
}

/** Normalise list responses: arrays, `{items}`, or any object with a single array value. */
export function toItems(data: unknown): Item[] {
  if (Array.isArray(data)) return data as Item[];
  if (data && typeof data === "object") {
    const o = data as Record<string, unknown>;
    if (Array.isArray(o.items)) return o.items as Item[];
    const arrays = Object.values(o).filter(Array.isArray);
    if (arrays.length === 1) return arrays[0] as Item[];
  }
  return [];
}

/** Deep-replace "{name}" string values inside a body. */
export function fillBody(body: unknown, vars: Record<string, string | undefined>): unknown {
  if (typeof body === "string") {
    const m = /^\{(\w+)\}$/.exec(body);
    return m ? vars[m[1]!] : body;
  }
  if (Array.isArray(body)) return body.map((b) => fillBody(b, vars));
  if (body && typeof body === "object") return Object.fromEntries(Object.entries(body).map(([k, v]) => [k, fillBody(v, vars)]));
  return body;
}

/** Request body for a registry create form: parsed input values (undefined = not sent) plus the fields' fixed values. */
export function buildBody(fields: Field[], values: Record<string, unknown>, vars: Record<string, string | undefined>): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  for (const f of fields) {
    let v = f.fixed !== undefined ? fillBody(f.fixed, vars) : values[f.name];
    if (v !== undefined && f.fixed === undefined) {
      if (f.type === "admin-key") v = [{ user_id: vars.me, public_key: v }];
      if (f.type === "installs" && v && typeof v === "object") {
        Object.assign(body, v);
        continue;
      }
      if (f.wrapKey) v = { [f.wrapKey]: v };
    }
    if (v !== undefined) body[f.name] = v;
  }
  return body;
}

export function isFeatureDisabled(e: unknown): boolean {
  return e instanceof ApiError && e.status === 404 && e.message === "feature not enabled";
}

export const tools = {
  get: (path: string) => request<unknown>("GET", path),
  list: async (path: string) => toItems(await request<unknown>("GET", path)),
  send: (method: string, path: string, body?: unknown) => request<unknown>(method, path, { body }),
  /** Probe a flagged feature: false when the backend says 404 "feature not enabled". */
  enabled: async (path: string) => {
    try {
      await request<unknown>("GET", path);
      return true;
    } catch (e) {
      return !isFeatureDisabled(e);
    }
  },
};
