// Matches services/agora/modules/vault/router.py (agora-vault/v1). The server only ever sees ciphertext.
import { http } from "./http";
import type { Envelope, EntryBody } from "@/lib/vault/crypto";

export interface VaultEntry {
  id: string;
  kind: string;
  sha256: string;
  seal_id: string | null;
  created_at: string;
  timestamp: string | null;
  encrypted_meta: { nonce: string; ct: string } | null;
  ciphertext?: string;
  nonce?: string;
  owner_wrapped_key?: Envelope;
}
export interface VaultShare {
  id: string;
  entry_id: string;
  owner_id: string;
  recipient_id: string;
  expires_at: string;
  revoked_at: string | null;
  state: "active" | "expired" | "revoked";
  view_only: boolean;
  watermark_id: string;
}
export interface ShareContent {
  share_id: string;
  entry_id: string;
  kind: string;
  sha256: string;
  seal_id: string | null;
  ciphertext: string;
  nonce: string;
  encrypted_meta: { nonce: string; ct: string } | null;
  wrapped_key: Envelope;
  watermark_id: string;
  expires_at: string;
  notice: string;
}
const e = encodeURIComponent;

export const vault = {
  putMyKey: (public_key: string) => http.put<{ user_id: string; public_key: string; alg: string }>("/vault/keys/me", { public_key }),
  getKey: (userId: string) => http.get<{ user_id: string; public_key: string; alg: string }>(`/vault/keys/${e(userId)}`),
  create: (body: EntryBody) => http.post<VaultEntry>("/vault/entries", body),
  list: () => http.get<VaultEntry[]>("/vault/entries"),
  get: (id: string) => http.get<VaultEntry>(`/vault/entries/${e(id)}`),
  remove: (id: string) => http.del<{ deleted: boolean }>(`/vault/entries/${e(id)}`),
  proof: (id: string) => http.get<Record<string, unknown>>(`/vault/entries/${e(id)}/proof`),
  share: (id: string, recipient_id: string, wrapped_key: Envelope, expires_in_hours: number) =>
    http.post<VaultShare>(`/vault/entries/${e(id)}/shares`, { recipient_id, wrapped_key, expires_in_hours }),
  shares: (id: string) => http.get<VaultShare[]>(`/vault/entries/${e(id)}/shares`),
  accessLog: (id: string) => http.get<{ user_id: string; share_id: string | null; action: string; at: string }[]>(`/vault/entries/${e(id)}/access-log`),
  revoke: (shareId: string) => http.post<VaultShare>(`/vault/shares/${e(shareId)}/revoke`),
  sharedWithMe: () => http.get<VaultShare[]>("/vault/shared-with-me"),
  openShare: (shareId: string) => http.get<ShareContent>(`/vault/shares/${e(shareId)}/content`),
};
