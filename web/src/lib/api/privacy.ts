// Matches services/agora/modules/account/privacy_routes.py, router.py (export, DELETE /me) and lifecycle.py.
import { authHeader, getSession } from "@/lib/auth/session";
import { ApiError, buildUrl, http, isMock, request } from "./http";
import type { AccountWire } from "./account";

export interface PrivacyPrefs {
  discoverable_by_email: boolean;
  search_engine_indexing: boolean;
  show_online_status: boolean;
  read_receipts: boolean;
}

export interface Lifecycle {
  status: string;
  deactivated_at: string | null;
  deletion_scheduled_at: string | null;
}

export const privacy = {
  get: () => http.get<PrivacyPrefs>("/account/privacy"),
  set: (p: Partial<PrivacyPrefs>) => http.put<PrivacyPrefs & { chat_applied: boolean }>("/account/privacy", p),
  lifecycle: async (): Promise<Lifecycle> => {
    const a = await http.get<AccountWire>("/account/me");
    return { status: a.status, deactivated_at: a.deactivated_at ?? null, deletion_scheduled_at: a.deletion_scheduled_at ?? null };
  },
  deactivate: () => http.post<Lifecycle>("/account/deactivate"),
  reactivate: () => http.post<Lifecycle>("/account/reactivate"),
  /** Deletes in 30 days; the account is deactivated meanwhile. */
  scheduleDeletion: () => http.del<{ deleted: boolean; scheduled: boolean; deletion_scheduled_at: string | null }>("/account/me"),
  /** Deletes at once (the UI asks the member to type DELETE first). */
  deleteNow: () => request<{ deleted: boolean }>("DELETE", "/account/me", { query: { now: true } }),
  cancelDeletion: () => http.post<Lifecycle>("/account/me/cancel-deletion"),
  /** The bundled export as a file: a zip from the API (JSON in mock mode). */
  exportFile: async (): Promise<{ blob: Blob; filename: string }> => {
    if (isMock()) {
      const data = await http.post<unknown>("/account/export");
      return { blob: new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }), filename: "agora-export.json" };
    }
    let res: Response;
    try {
      res = await fetch(buildUrl("/account/export", { format: "zip" }), { method: "POST", headers: { ...authHeader(getSession()) } });
    } catch {
      throw new ApiError(0, "Could not reach Agora. Check your connection and try again.");
    }
    if (!res.ok) throw new ApiError(res.status, "Your data could not be prepared just now. Please try again.");
    return { blob: await res.blob(), filename: "agora-export.zip" };
  },
};
