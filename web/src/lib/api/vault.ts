// Matches services/agora/modules/vault/router.py (agora-vault/v1). The server only ever sees ciphertext.
import { http } from "./http";
import type { Envelope, EntryBody } from "@/lib/vault/crypto";

export interface VaultEntry {
  id: string;
  kind: string;
  sha256: string;
  /** how sha256 (the content commitment) was made; "sha256" = legacy unkeyed hash (Kimi H3) */
  commit_alg?: string;
  commitment_legacy?: boolean;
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
  recipient_fingerprint?: string | null;
  /** The recipient replaced the key this share was wrapped to. */
  recipient_key_changed?: boolean;
}
export interface VaultKey {
  user_id: string;
  public_key: string;
  alg: string;
  fingerprint?: string;
  changed_at?: string | null;
  recently_changed?: boolean;
}
export interface KeyFingerprint extends VaultKey {
  verified_fingerprint: string | null;
  verified_at: string | null;
  status: "verified" | "unverified" | "changed";
}
export interface KeyHistoryItem { fingerprint: string; public_key: string; created_at: string; retired_at: string | null }
/** detail of a 401 when replacing a key needs a fresh sign-in, or of a 409 when a key already exists. */
export interface KeyErrorDetail { code?: "reauth_required" | "key_exists"; message?: string; max_age?: number; current_fingerprint?: string | null }
export interface ShareContent {
  share_id: string;
  entry_id: string;
  kind: string;
  sha256: string;
  /** how sha256 (the content commitment) was made; "sha256" = legacy unkeyed hash (Kimi H3) */
  commit_alg?: string;
  commitment_legacy?: boolean;
  seal_id: string | null;
  ciphertext: string;
  nonce: string;
  encrypted_meta: { nonce: string; ct: string } | null;
  wrapped_key: Envelope;
  watermark_id: string;
  expires_at: string;
  notice: string;
  recipient_key_changed?: boolean;
}
const e = encodeURIComponent;

export const vault = {
  /** First key: just the public key. Replacing a key: also the fingerprint of the key being replaced, and a sign-in
   *  within the last 5 minutes (401 detail.code "reauth_required" otherwise). */
  putMyKey: (public_key: string, expected_fingerprint?: string) =>
    http.put<VaultKey & { replaced?: boolean }>("/vault/keys/me", expected_fingerprint ? { public_key, expected_fingerprint } : { public_key }),
  getKey: (userId: string) => http.get<VaultKey>(`/vault/keys/${e(userId)}`),
  keyHistory: () => http.get<KeyHistoryItem[]>("/vault/keys/me/history"),
  fingerprint: (userId: string) => http.get<KeyFingerprint>(`/vault/keys/${e(userId)}/fingerprint`),
  safetyNumber: (userId: string) =>
    http.get<{ user_id: string; safety_number: string; my_fingerprint: string; their_fingerprint: string }>(`/vault/keys/${e(userId)}/safety-number`),
  verifyKey: (userId: string, fingerprint: string) => http.post<KeyFingerprint>(`/vault/keys/${e(userId)}/verify`, { fingerprint }),
  unverifyKey: (userId: string) => http.del<{ verified: boolean }>(`/vault/keys/${e(userId)}/verify`),
  create: (body: EntryBody) => http.post<VaultEntry>("/vault/entries", body),
  list: () => http.get<VaultEntry[]>("/vault/entries"),
  get: (id: string) => http.get<VaultEntry>(`/vault/entries/${e(id)}`),
  remove: (id: string) => http.del<{ deleted: boolean }>(`/vault/entries/${e(id)}`),
  proof: (id: string) => http.get<Record<string, unknown>>(`/vault/entries/${e(id)}/proof`),
  share: (id: string, recipient_id: string, wrapped_key: Envelope, expires_in_hours: number,
    opts: { recipient_fingerprint?: string; acknowledge_key_change?: boolean } = {}) =>
    http.post<VaultShare>(`/vault/entries/${e(id)}/shares`, { recipient_id, wrapped_key, expires_in_hours, ...opts }),
  shares: (id: string) => http.get<VaultShare[]>(`/vault/entries/${e(id)}/shares`),
  accessLog: (id: string) => http.get<{ user_id: string; share_id: string | null; action: string; at: string }[]>(`/vault/entries/${e(id)}/access-log`),
  revoke: (shareId: string) => http.post<VaultShare>(`/vault/shares/${e(shareId)}/revoke`),
  sharedWithMe: () => http.get<VaultShare[]>("/vault/shared-with-me"),
  openShare: (shareId: string) => http.get<ShareContent>(`/vault/shares/${e(shareId)}/content`),
};
