// Matches services/agora/modules/vault/recovery_router.py. Only ciphertext, wrapped shares and public keys go here:
// the recovery key, shares in the clear and the identity private key never leave the device.
import { http } from "./http";
import type { Envelope } from "@/lib/vault/crypto";
import type { BackupBody } from "@/lib/crypto/recovery";

export interface StoredBackup extends BackupBody { created_at: string; updated_at: string }
export interface RecoveryContacts {
  threshold: number | null;
  matches_backup: boolean;
  updated_at: string | null;
  contacts: { contact_id: string; display_name: string }[];
}
export interface HeldShare { owner_id: string; display_name: string; threshold: number; since: string }
export interface RecoveryRequest {
  id: string;
  status: "open" | "completed" | "cancelled" | "expired";
  threshold: number;
  temp_public_key: string;
  created_at: string;
  release_at: string;
  expires_at: string;
  approvals: number;
  released: boolean;
  contacts: { contact_id: string; display_name: string; state: "pending" | "approved" | "declined" }[];
  shares: Envelope[];
}
export interface IncomingRequest {
  id: string;
  owner_id: string;
  display_name: string;
  created_at: string;
  expires_at: string;
  temp_public_key: string;
  my_envelope: Envelope;
}
const e = encodeURIComponent;

export const vaultBackup = {
  putBackup: (body: BackupBody) => http.put<StoredBackup>("/vault/keys/me/backup", body),
  getBackup: () => http.get<StoredBackup>("/vault/keys/me/backup"),
  deleteBackup: () => http.del<{ deleted: boolean }>("/vault/keys/me/backup"),
  putContacts: (threshold: number, shares: { contact_id: string; envelope: Envelope }[]) =>
    http.put<RecoveryContacts>("/vault/recovery/contacts", { threshold, shares }),
  getContacts: () => http.get<RecoveryContacts>("/vault/recovery/contacts"),
  deleteContacts: () => http.del<{ deleted: boolean }>("/vault/recovery/contacts"),
  held: () => http.get<HeldShare[]>("/vault/recovery/held"),
  createRequest: (temp_public_key: string) => http.post<RecoveryRequest>("/vault/recovery/requests", { temp_public_key }),
  myRequest: () => http.get<RecoveryRequest | null>("/vault/recovery/requests/mine"),
  incoming: () => http.get<IncomingRequest[]>("/vault/recovery/requests/incoming"),
  cancel: (id: string) => http.post<RecoveryRequest>(`/vault/recovery/requests/${e(id)}/cancel`),
  complete: (id: string) => http.post<RecoveryRequest>(`/vault/recovery/requests/${e(id)}/complete`),
  approve: (id: string, envelope: Envelope) => http.post<{ request_id: string; decision: string }>(`/vault/recovery/requests/${e(id)}/approve`, { envelope }),
  decline: (id: string) => http.post<{ request_id: string; decision: string }>(`/vault/recovery/requests/${e(id)}/decline`),
};
