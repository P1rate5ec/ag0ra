// Matches services/agora/modules/business/router.py (prefix /v1/business). No call here can list or search members.
import { http } from "./http";

export type Category = "hiring" | "consulting" | "advisory" | "beta_testing" | "research_partnership" | "pilot";
export type OrgKind = "startup" | "business";
export const CATEGORY_LABEL: Record<Category, string> = {
  hiring: "Hiring", consulting: "Consulting", advisory: "Advisory roles", beta_testing: "Beta testing",
  research_partnership: "Research partnerships", pilot: "Pilot projects",
};
export const STAGE_LABEL: Record<string, string> = {
  idea: "Idea", pre_seed: "Pre-seed", seed: "Seed", series_a: "Series A", growth: "Growth", established: "Established",
};

export interface Plan {
  id: string; label: string; price_minor: number | null; currency: string; kinds: OrgKind[]; seats: number;
  open_briefs: number; contacts_per_month: number; verified_badge: boolean; summary: string;
}
export interface PlansInfo {
  plans: Plan[]; categories: Category[]; stages: string[]; never_for_sale: string[]; annual_months_charged: number; members_pay: number;
}
export interface Brief {
  id: string; org_id: string; category: Category; title: string; body: string; fields: string[]; compensation: string;
  remote: boolean; status: "open" | "closed"; created_at: string | null;
  org?: { slug: string; name: string; kind: OrgKind; verified: boolean }; matches_my_fields?: boolean;
}
export interface DirectoryEntry {
  slug: string; name: string; kind: OrgKind; tagline: string; fields: string[]; stage: string; looking_for: Category[];
  location: string; verified: boolean; open_briefs: number;
}
export interface Org extends Omit<DirectoryEntry, "open_briefs"> {
  id: string; about: string; website: string; team_size: number; founded_year: number | null; plan_label: string;
  open_briefs: Brief[]; my_role?: "owner" | "admin" | "member" | null;
}
export interface OrgIn {
  name: string; kind: OrgKind; tagline?: string; about?: string; website?: string; location?: string; fields?: string[];
  stage?: string; team_size?: number; looking_for?: Category[];
}
export interface BriefIn { category: Category; title: string; body: string; fields?: string[]; compensation?: string; remote?: boolean }
export interface Persona { pen_name: string; badges: string[] }
export interface Hand { id: string; brief_id: string; note: string; status: string; conversation_id: string | null; member: Persona }
export interface OptIn { categories: Category[]; paused: boolean }
export interface MyBusiness {
  orgs: { seat_id: string; role: string; accepted: boolean; slug: string; name: string; kind: OrgKind; plan: string; status: string }[];
  hands: { id: string; brief_id: string; org: string; status: string }[];
  intros: { id: string; org: string; category: Category; message: string; status: string; conversation_id: string | null }[];
  optin: OptIn;
}
export interface Usage { plan: string; label: string; intros_used: number; intros_quota: number; open_briefs: number; open_briefs_quota: number; seats_quota: number }

const b = "/business";
export const business = {
  plans: () => http.get<PlansInfo>(`${b}/plans`),
  directory: (q: { kind?: string; field?: string; looking_for?: string; q?: string } = {}) => http.get<DirectoryEntry[]>(`${b}/directory`, q),
  org: (slug: string) => http.get<Org>(`${b}/orgs/${encodeURIComponent(slug)}`),
  briefs: (category?: string) => http.get<Brief[]>(`${b}/briefs`, { category }),
  me: () => http.get<MyBusiness>(`${b}/me`),
  setOptIn: (o: OptIn) => http.put<OptIn>(`${b}/me/optin`, o),
  stopAll: () => http.post<OptIn>(`${b}/me/stop-all`),
  raiseHand: (briefId: string, note: string) => http.post<{ id: string }>(`${b}/briefs/${briefId}/hands`, { note }),
  answerIntro: (id: string, accept: boolean) => http.post<{ id: string; status: string }>(`${b}/intros/${id}/answer`, { accept }),
  answerSeat: (id: string, accept: boolean) => http.post<{ seat_id: string; accepted: boolean }>(`${b}/seats/${id}/answer`, { accept }),
  createOrg: (o: OrgIn) => http.post<Org>(`${b}/orgs`, o),
  createBrief: (slug: string, x: BriefIn) => http.post<Brief>(`${b}/orgs/${slug}/briefs`, x),
  closeBrief: (id: string) => http.post<Brief>(`${b}/briefs/${id}/close`),
  hands: (slug: string) => http.get<Hand[]>(`${b}/orgs/${slug}/hands`),
  answerHand: (id: string, accept: boolean) => http.post<{ id: string; status: string }>(`${b}/hands/${id}/answer`, { accept }),
  usage: (slug: string) => http.get<Usage>(`${b}/orgs/${slug}/usage`),
  requestPlan: (slug: string, plan: string, cycle: "monthly" | "annual") => http.post<{ id: string; note: string }>(`${b}/orgs/${slug}/plan-requests`, { plan, cycle }),
};

export function priceLabel(p: Plan): string {
  if (p.price_minor === null) return "Custom";
  if (p.price_minor === 0) return "Free";
  return `${p.currency} ${(p.price_minor / 100).toLocaleString("en-CA")}/mo`;
}
