// Mock of the unverified identity claim routes (services/agora/modules/integrations/router.py):
// GET /integrations/identity/search, GET|DELETE /integrations/identity, POST /integrations/identity/claim.
import type { Fixtures } from "./fixtures";
import type { AuthorHit, IdentityClaim } from "../integrations";

let claim: IdentityClaim | null = null;
let searches = 0;
export function resetIdentity(): void {
  claim = null;
  searches = 0;
}

const AUTHORS: AuthorHit[] = [
  { id: "A5000000001", display_name: "Ada Okafor", orcid: "0000-0002-1825-0097", works_count: 12, institution: "University of Lagos",
    topics: ["Phenology", "Model calibration"] },
  { id: "A5000000002", display_name: "A. Okafor", orcid: null, works_count: 3, institution: "", topics: [] },
];

function err(status: number, message: string): never {
  throw Object.assign(new Error(message), { status });
}

export function identitySearch(q: string): { results: AuthorHit[] } {
  if (q.trim().length < 2) err(422, "type 2 to 100 characters of your name");
  if (++searches > 10) err(429, "too many lookups; wait a minute and try again");
  if (/^(zzz|nobody)/i.test(q.trim())) return { results: [] };
  if (/^fail/i.test(q.trim())) err(502, "OpenAlex did not respond usefully");
  return { results: AUTHORS };
}

export function identityClaim(db: Fixtures, body: { consent?: boolean; identity?: string; display_name?: string }) {
  if (!body.consent) err(400, "explicit consent is required before importing");
  const id = (body.identity ?? "").trim();
  if (!/^(A\d{3,15}|\d{4}-\d{4}-\d{4}-\d{3}[\dX])$/.test(id)) err(422, "enter a valid ORCID iD (0000-0000-0000-0000) or pick an author page");
  if (claim && claim.account_id !== id) err(409, "you can claim one unverified identity at a time; remove it first");
  claim = { source: "openalex", status: "connected", account_id: id, display_name: (body.display_name ?? "").slice(0, 200),
    unverified: true, verified: false, last_sync: new Date().toISOString() };
  const works = (db.works[db.me.user_id] ?? []).map((w) => ({ ...w, unverified: true }));
  db.works[db.me.user_id] = works;
  return { claim, imported: works.length };
}

export const identityGet = () => ({ claim });

export function identityRemove(db: Fixtures) {
  const n = claim ? (db.works[db.me.user_id] ?? []).length : 0;
  if (claim) db.works[db.me.user_id] = [];
  claim = null;
  return { deleted_works: n };
}
