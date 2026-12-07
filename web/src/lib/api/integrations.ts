// Matches services/agora/modules/integrations/router.py (connect needs explicit consent).
import { http } from "./http";

export interface Work {
  title: string;
  abstract?: string | null;
  doi?: string | null;
  year?: number | null;
  topics?: { name: string; field: string }[];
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
  myWorks: () => http.get<Work[]>("/integrations/works"),
  /**
   * TODO(reconcile): the API has no route for another user's works (only GET /integrations/works for yourself).
   * Returns [] for other users until one exists.
   */
  worksFor: async (userId: string, myId?: string) => (userId === myId ? integrations.myWorks() : []),
};
