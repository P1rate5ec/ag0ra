/**
 * The waitlist API answers in English (FastAPI `detail`). The pages show their own words instead, in the visitor's
 * language, chosen by HTTP status and, for a 422, by which field the server named. The server's text is never shown.
 */
import { ApiError } from "@/lib/api/http";
import type { WaitlistWords } from "./wording";

export type ProblemField = "email" | "field" | "other" | "consent" | null;
export interface WaitlistProblem { field: ProblemField; message: string }
export type WaitlistAction = "join" | "confirm" | "unsubscribe" | "load";

/** Which form field a 422 is about: FastAPI's list (`loc`) or the router's own string details. */
function field422(detail: unknown, message: string): ProblemField {
  if (Array.isArray(detail)) {
    const locs = detail.flatMap((d) => ((d ?? {}) as { loc?: unknown[] }).loc ?? []).map(String);
    if (locs.includes("email")) return "email";
    if (locs.includes("field_other")) return "other";
    if (locs.includes("field")) return "field";
    if (locs.includes("consent")) return "consent";
    return null;
  }
  const text = typeof detail === "string" ? detail : message;
  if (/^e-?mail\b/i.test(text)) return "email";
  if (/tick the box/i.test(text)) return "consent";
  if (/field of research/i.test(text)) return "field";
  return null;
}

export function waitlistProblem(e: unknown, w: WaitlistWords, action: WaitlistAction): WaitlistProblem {
  const status = e instanceof ApiError ? e.status : -1;
  if (status === 0) return { field: null, message: w.network };
  if (status === 429) return { field: null, message: w.tooMany };
  if (status === 409) return { field: "consent", message: w.stale };
  if (status === 403) return { field: null, message: w.closed };
  if (status === 400 && action === "confirm") return { field: null, message: w.confirmInvalid };
  if (status === 400 && action === "unsubscribe") return { field: null, message: w.unsubInvalid };
  if (status === 422 && e instanceof ApiError) {
    const f = field422(e.detail, e.message);
    const message = { email: w.badEmail, other: w.otherTooLong, field: w.needField, consent: w.needConsent }[f ?? "email"];
    return f ? { field: f, message } : { field: null, message: w.invalid };
  }
  if (status >= 500) return { field: null, message: w.serverError };
  return { field: null, message: action === "load" ? w.loadError : w.failed };
}
