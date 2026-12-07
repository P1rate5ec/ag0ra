// Matches services/agora/modules/support/router.py, plus the API's public /healthz and /readyz (services/agora/main.py).
import { config } from "@/lib/config";
import { ApiError, http } from "./http";

export const SUPPORT_CATEGORIES = ["account", "security", "safety", "billing", "bug", "feature", "privacy", "other"] as const;
export type SupportCategory = (typeof SUPPORT_CATEGORIES)[number];
export const PRIVACY_KINDS = ["access", "correct", "delete", "withdraw_consent"] as const;
export type PrivacyKind = (typeof PRIVACY_KINDS)[number];
export type TicketStatus = "open" | "waiting" | "closed";

export const CATEGORY_LABELS: Record<SupportCategory, string> = {
  account: "My account or signing in",
  security: "Security (two-factor, passkeys, a device I don't recognise)",
  safety: "Safety (someone is bothering me)",
  billing: "Payments and billing",
  bug: "Something is broken",
  feature: "An idea or feature request",
  privacy: "A privacy or legal request",
  other: "Something else",
};
export const PRIVACY_KIND_LABELS: Record<PrivacyKind, string> = {
  access: "Give me a copy of my personal information",
  correct: "Correct my personal information",
  delete: "Delete my personal information",
  withdraw_consent: "Withdraw a consent I gave",
};
export const STATUS_LABELS: Record<TicketStatus, string> = { open: "Waiting on Agora", waiting: "Waiting on you", closed: "Closed" };

export interface TicketMessage { id: string; from_staff: boolean; body: string; created_at: string | null; author_id?: string | null }
export interface Ticket {
  id: string;
  category: SupportCategory;
  privacy_kind: PrivacyKind | null;
  subject: string;
  status: TicketStatus;
  created_at: string | null;
  last_activity_at: string | null;
  due_by: string | null;
  messages?: TicketMessage[];
  user_id?: string | null;
  source?: "member" | "signed_out";
  contact_email?: string | null;
}
export interface NewTicket { category: SupportCategory; subject: string; body: string; privacy_kind?: PrivacyKind }
export interface SignedOutContact { email: string; subject: string; body: string }

export type PartState = "up" | "down" | "unknown";
export interface HealthReport { checkedAt: string; parts: { key: string; label: string; state: PartState; note?: string }[] }

const enc = encodeURIComponent;

export const support = {
  create: (t: NewTicket) => http.post<Ticket>("/support/tickets", t),
  contactSignedOut: (c: SignedOutContact) =>
    http.post<{ id: string; status: TicketStatus; received: boolean }>("/support/contact", { ...c, category: "account" }),
  mine: async () => (await http.get<{ items: Ticket[] }>("/support/tickets")).items,
  get: (id: string) => http.get<Ticket>(`/support/tickets/${enc(id)}`),
  reply: (id: string, body: string) => http.post<Ticket>(`/support/tickets/${enc(id)}/reply`, { body }),
  close: (id: string) => http.post<Ticket>(`/support/tickets/${enc(id)}/close`),
  queue: async (status: TicketStatus | "" = "open", category?: SupportCategory) =>
    (await http.get<{ items: Ticket[] }>("/support/queue", { status: status || undefined, category })).items,
  staffGet: (id: string) => http.get<Ticket>(`/support/queue/${enc(id)}`),
  staffReply: (id: string, body: string, status: TicketStatus = "waiting") =>
    http.post<Ticket>(`/support/queue/${enc(id)}/reply`, { body, status }),
  setStatus: (id: string, status: TicketStatus) => http.post<Ticket>(`/support/queue/${enc(id)}/status`, { status }),
  health: checkHealth,
};

async function probe(path: string): Promise<{ ok: boolean; body: unknown; reached: boolean }> {
  try {
    return { ok: true, body: await http.get<unknown>(path, undefined, config.apiUrl), reached: true };
  } catch (e) {
    if (e instanceof ApiError) return { ok: false, body: e.detail ?? parseMaybe(e.message), reached: e.status !== 0 };
    return { ok: false, body: undefined, reached: false };
  }
}

function parseMaybe(s: string): unknown {
  try {
    return JSON.parse(s);
  } catch {
    return undefined;
  }
}

/** Up/down per part from the API's public health checks. The checks never reveal module names or settings. */
export async function checkHealth(): Promise<HealthReport> {
  const [live, ready] = await Promise.all([probe("/healthz"), probe("/readyz")]);
  const checks = ((ready.body ?? {}) as { checks?: Record<string, string> }).checks ?? {};
  const fromCheck = (v: string | undefined): PartState => (!ready.reached ? "unknown" : v === undefined ? "unknown" : v === "ok" ? "up" : "down");
  return {
    checkedAt: new Date().toISOString(),
    parts: [
      { key: "web", label: "Website", state: "up" },
      { key: "api", label: "Agora service", state: live.ok ? "up" : "down" },
      { key: "database", label: "Storage", state: live.ok ? fromCheck(checks["database"]) : "unknown" },
      { key: "features", label: "Features", state: live.ok ? fromCheck(checks["modules"]) : "unknown",
        note: "Down here means some features are switched off while we fix them." },
    ],
  };
}
