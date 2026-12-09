// Matches services/agora/modules/integrations/router.py (connect needs explicit consent).
import { http } from "./http";

export interface Work {
  title: string;
  abstract?: string | null;
  doi?: string | null;
  year?: number | null;
  topics?: { name: string; field: string }[];
  /** Imported with the ORCID iD from the member's ORCID sign-in. */
  verified?: boolean;
  /** Nobody proved the member owns the identity these came from (pasted iD or picked author page). */
  unverified?: boolean;
}

/** One OpenAlex author page from the name search. All text is untrusted third-party data: render it as text only. */
export interface AuthorHit {
  id: string;
  display_name: string;
  orcid: string | null;
  works_count: number;
  institution: string;
  topics: string[];
}

export interface IdentityClaim {
  source: string;
  status: string;
  account_id: string;
  display_name: string;
  unverified: boolean;
  verified: boolean;
  last_sync: string | null;
}

export interface VerifiedImport {
  orcid: string;
  imported: Record<string, number>;
  errors: Record<string, string>;
  works: Work[];
}

export interface ImportConsent {
  orcid: boolean;
  openalex: boolean;
  orcid_id?: string;
}

export const integrations = {
  connections: () => http.get<{ sources: string[]; connections: Record<string, unknown>[] }>("/integrations"),
  connect: (source: string, accountId?: string) =>
    http.post<Record<string, unknown>>(`/integrations/${encodeURIComponent(source)}/connect`, { consent: true, account_id: accountId ?? null }),
  sync: (source: string) => http.post<{ source: string; count: number }>(`/integrations/${encodeURIComponent(source)}/sync`, {}),
  /** Connect each source the user consented to. */
  setConsent: async (c: ImportConsent) => {
    if (c.orcid) await integrations.connect("orcid", c.orcid_id);
    if (c.openalex) await integrations.connect("openalex");
  },
  /** Sync the consented sources; returns the number of works imported. */
  runImport: async (c: ImportConsent) => {
    let n = 0;
    for (const s of ["orcid", "openalex"] as const) if (c[s]) n += (await integrations.sync(s)).count;
    return n;
  },
  /** Can the member import verified works (signed in with ORCID)? */
  verified: () => http.get<{ available: boolean; orcid: string | null; sources: string[] }>("/integrations/verified"),
  /** Onboarding's optional import: uses only the signed-in ORCID iD (the server refuses without one). */
  verifiedImport: (sources: ("orcid" | "openalex")[]) => http.post<VerifiedImport>("/integrations/verified-import", { sources }),
  /** Self-service path (no ORCID sign-in): search OpenAlex authors by name. Rate limited (429). */
  searchAuthors: (q: string) => http.get<{ results: AuthorHit[] }>("/integrations/identity/search", { q }),
  /** Import works for a pasted ORCID iD or a picked author id, through OpenAlex only. Always unverified. */
  claimIdentity: (identity: string, displayName = "") =>
    http.post<{ claim: IdentityClaim; imported: number }>("/integrations/identity/claim", { consent: true, identity, display_name: displayName }),
  myIdentity: () => http.get<{ claim: IdentityClaim | null }>("/integrations/identity"),
  /** Remove the unverified identity and delete the works imported from it. */
  removeIdentity: () => http.del<{ deleted_works: number }>("/integrations/identity"),
  myWorks: () => http.get<Work[]>("/integrations/works"),
  /**
   * TODO(reconcile): the API has no route for another user's works (only GET /integrations/works for yourself).
   * Returns [] for other users until one exists.
   */
  worksFor: async (userId: string, myId?: string) => (userId === myId ? integrations.myWorks() : []),
};
