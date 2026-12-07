// Matches services/agora/modules/surveys/router.py. Owners only ever get aggregates; respondents never see who owns
// a survey (pen name, "An Agora research team", or the sponsor). Request bodies are built by the helpers below so the
// OpenAPI contract test (src/lib/__tests__/contract.test.ts) checks exactly what the screens send.
import { http } from "./http";

export const QUESTION_TYPES = ["single", "multi", "scale", "number", "text", "attention"] as const;
export type QuestionType = (typeof QUESTION_TYPES)[number];
export const QUESTION_LABELS: Record<QuestionType, string> = {
  single: "One choice", multi: "Several choices", scale: "Scale", number: "Number", text: "Free text",
  attention: "Attention check",
};
export const REJECT_REASONS = ["incites_violence", "illegal"] as const;
export const REJECT_LABELS: Record<(typeof REJECT_REASONS)[number], string> = {
  incites_violence: "Directly incites violence", illegal: "Illegal content",
};
export const MAX_QUESTIONS = 40;

export interface Question {
  id: string;
  type: QuestionType;
  text: string;
  required: boolean;
  options?: string[];
  expected?: string;
  min?: number | null;
  max?: number | null;
  labels?: string[];
}
export interface Ethics { board: string; protocol_id: string; approved: boolean; institution: string; contact: string }
export type SurveyStatus = "draft" | "live" | "in_review" | "paused" | "closed" | "rejected" | "removed";
export interface OwnedSurvey {
  id: string; audience: "agora" | "group"; group_id: string | null; title: string; description: string;
  questions: Question[]; targeting: { fields?: string[]; topics?: string[] }; consent_text: string; ethics: Partial<Ethics>;
  raw_export: boolean; retention_days: number; min_k: number; status: SurveyStatus; max_responses: number;
  duration_days: number; paid: boolean; price_minor: number; currency: string; sponsored: boolean; sponsor_name: string;
  review_status: string | null; review_reason: string | null; review_note: string | null; likes: number; dislikes: number;
  closes_at: string | null;
}
export interface SurveyInput {
  audience?: "agora" | "group";
  group_id?: string | null;
  title?: string;
  description?: string;
  questions?: Partial<Question>[];
  targeting?: { fields: string[]; topics: string[] };
  consent_text?: string;
  ethics?: Partial<Ethics>;
  raw_export?: boolean;
  retention_days?: number;
  min_k?: number;
  sponsored?: boolean;
  sponsor_name?: string;
}
export interface Pricing {
  group_polls: string; currency: string;
  agora_survey: { price_minor: number; max_responses: number; duration_days: number };
  sponsored_survey: { price_minor: number; max_responses: number; duration_days: number; review: string };
}
export type PublishResult =
  | { status: "live"; survey_id: string; closes_at: string }
  | { status: "in_review"; survey_id: string }
  | { status: "payment_required"; survey_id: string; message: string; price_minor: number; currency: string;
      shortfall_minor: number; checkout: { checkout_id: string | null; url: string | null } };
export interface AvailableSurvey {
  id: string; title: string; audience: "agora" | "group"; group_id: string | null; by: string; questions: number;
  sponsored: boolean; label: string | null; likes: number; dislikes: number; closes_at: string | null;
}
export interface PublicSurvey {
  id: string; audience: "agora" | "group"; title: string; description: string; by: string; sponsored: boolean;
  label: string | null; likes: number; dislikes: number; questions: Question[]; consent_text: string; ethics: Partial<Ethics>;
  raw_export: boolean; retention_days: number; min_k: number; closes_at: string | null; privacy: string;
}
export type AnswerValue = string | number | string[];
export interface Cell { option: string | number; count: number | null; label?: string }
export interface QuestionResult {
  id: string; type: QuestionType; text: string; answered: number; options?: Cell[]; mean?: number | null;
  median?: number | null; q1?: number | null; q3?: number | null; answers?: string[];
}
export type Results =
  | { survey_id: string; status: string; min_k: number; released: false; message: string }
  | { survey_id: string; status: string; min_k: number; released: true; responses: number;
      updates_in_batches_of: number | null; questions: QuestionResult[] };
export interface Prefs { opted_in: boolean; interests: string[]; show_sponsored: boolean }
export interface Comment { id: string; author: string; text: string; created_at: string; mine: boolean }
export interface QueueItem {
  id: string; title: string; description: string; sponsor_name: string; questions: Question[]; consent_text: string;
  targeting: { fields?: string[]; topics?: string[] }; submitted_at: string | null; policy: string;
}

/** Clean a builder question into what the API validates (service.validate_questions). */
export function questionBody(q: Partial<Question>, i: number): Partial<Question> {
  const type = q.type ?? "single";
  const out: Partial<Question> = { id: q.id || `q${i + 1}`, type, text: (q.text ?? "").trim(), required: type === "attention" ? true : q.required ?? true };
  if (type === "single" || type === "multi" || type === "attention") out.options = (q.options ?? []).map((o) => o.trim()).filter(Boolean);
  if (type === "attention") out.expected = q.expected;
  if (type === "scale") {
    out.min = q.min ?? 1;
    out.max = q.max ?? 5;
    out.labels = (q.labels ?? []).map((l) => l.trim()).filter(Boolean).slice(0, 2);
  }
  if (type === "number") {
    out.min = q.min ?? null;
    out.max = q.max ?? null;
  }
  return out;
}

/** The POST/PATCH body. Group polls never send Agora-wide-only fields. */
export function surveyBody(s: SurveyInput): SurveyInput {
  const body: SurveyInput = {
    title: s.title?.trim() ?? "", description: s.description ?? "",
    questions: (s.questions ?? []).map(questionBody),
  };
  if (s.audience) body.audience = s.audience;
  if (s.audience === "group" || s.group_id) body.group_id = s.group_id ?? null;
  if (s.min_k !== undefined) body.min_k = s.min_k;
  if (s.audience !== "group") {
    body.targeting = { fields: s.targeting?.fields ?? [], topics: s.targeting?.topics ?? [] };
    body.consent_text = s.consent_text ?? "";
    body.ethics = { board: "", protocol_id: "", institution: "", contact: "", approved: false, ...s.ethics };
    body.raw_export = s.raw_export ?? false;
    body.retention_days = s.retention_days ?? 365;
    body.sponsored = s.sponsored ?? false;
    body.sponsor_name = s.sponsored ? s.sponsor_name ?? "" : "";
  }
  return body;
}

export function money(minor: number, currency: string): string {
  return `${currency} ${(minor / 100).toFixed(2)}`;
}

const e = encodeURIComponent;
export const surveys = {
  pricing: () => http.get<Pricing>("/surveys/pricing"),
  create: (s: SurveyInput) => http.post<OwnedSurvey>("/surveys", surveyBody(s)),
  mine: () => http.get<OwnedSurvey[]>("/surveys/mine"),
  get: (id: string) => http.get<OwnedSurvey>(`/surveys/${e(id)}`),
  update: (id: string, s: SurveyInput) => {
    const { audience: _a, group_id: _g, ...rest } = surveyBody(s);
    void _a; void _g;
    return http.patch<OwnedSurvey>(`/surveys/${e(id)}`, rest);
  },
  reach: (id: string) => http.get<{ survey_id: string; reach: string }>(`/surveys/${e(id)}/reach`),
  publish: (id: string) => http.post<PublishResult>(`/surveys/${e(id)}/publish`),
  close: (id: string) => http.post<OwnedSurvey>(`/surveys/${e(id)}/close`),
  remove: (id: string) => http.del<void>(`/surveys/${e(id)}`),
  results: (id: string) => http.get<Results>(`/surveys/${e(id)}/results`),
  exportUrl: (id: string, format: "json" | "csv") => `/surveys/${e(id)}/export?format=${format}`,
  exportJson: (id: string) => http.get<Record<string, unknown>>(`/surveys/${e(id)}/export`, { format: "json" }),
  available: () => http.get<AvailableSurvey[]>("/surveys/available"),
  take: (id: string) => http.get<PublicSurvey>(`/surveys/${e(id)}/take`),
  answer: (id: string, consent: boolean, answers: Record<string, AnswerValue>) =>
    http.post<{ status: string; can_withdraw_until: string | null }>(`/surveys/${e(id)}/answers`, { consent, answers }),
  withdraw: (id: string) => http.del<{ status: string }>(`/surveys/${e(id)}/answers/mine`),
  report: (id: string, reason: string) => http.post<{ status: string }>(`/surveys/${e(id)}/report`, { reason }),
  prefs: () => http.get<Prefs>("/surveys/prefs"),
  setPrefs: (p: Partial<Prefs>) => http.put<Prefs>("/surveys/prefs", p),
  react: (id: string, value: "like" | "dislike" | "none") => http.post<{ likes: number; dislikes: number; mine?: string }>(`/surveys/${e(id)}/reaction`, { value }),
  comments: (id: string) => http.get<Comment[]>(`/surveys/${e(id)}/comments`),
  comment: (id: string, text: string) => http.post<Comment>(`/surveys/${e(id)}/comments`, { text }),
  removeComment: (cid: string) => http.del<Record<string, unknown>>(`/surveys/comments/${e(cid)}`),
  reportComment: (cid: string, reason: string) => http.post<Record<string, unknown>>(`/surveys/comments/${e(cid)}/report`, { reason }),
  queue: () => http.get<QueueItem[]>("/surveys/review/queue"),
  review: (id: string, decision: "approve" | "reject", reason = "", note = "") =>
    http.post<{ survey_id: string; review_status: string; status: string }>(`/surveys/${e(id)}/review`, { decision, reason, note }),
};
