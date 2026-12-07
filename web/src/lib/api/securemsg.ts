// Matches services/agora/modules/securemsg/router.py. The server is a public-key directory plus a sealed mailbox:
// it never receives a private key or plaintext. Other people's ids travel in request bodies only, never in URLs.
import { http } from "./http";
import type { Bundle, Header, WrappedKey } from "@/lib/securemsg/protocol";

export type Suite = "openpgp" | "agora-e2e/v1";
export interface SecureConfig {
  suites: Suite[]; default_suite: Suite; pq_enabled: boolean; retention_days: number; max_devices: number;
  min_expiry_seconds: number;
}
export interface PublicDevice { device_id: string; suite: Suite; bundle: Bundle | null; openpgp_key: string | null }
export interface DeviceBody { suite: Suite; bundle?: Bundle; openpgp_key?: string }
export interface MessageBody {
  mode: Suite;
  header: Header;
  nonce: string;
  ciphertext: string;
  deliveries: { device_id: string; wrapped_key?: WrappedKey | null }[];
  expires_in_seconds?: number;
}
export interface InboxItemWire {
  delivery_id: string; sender_user_id: string; mode: Suite; header: Header; nonce: string; ciphertext: string;
  wrapped_key: WrappedKey | null; expires_at: string;
}

export const securemsg = {
  config: () => http.get<SecureConfig>("/securemsg/config"),
  register: (body: DeviceBody) => http.post<PublicDevice>("/securemsg/devices", body),
  myDevices: () => http.get<{ devices: PublicDevice[] }>("/securemsg/devices/me"),
  rotatePrekey: (deviceId: string, bundle: Bundle) => http.put<PublicDevice>(`/securemsg/devices/${encodeURIComponent(deviceId)}/prekey`, { bundle }),
  revoke: (deviceId: string) => http.del<{ revoked: string }>(`/securemsg/devices/${encodeURIComponent(deviceId)}`),
  bundles: (user_ids: string[]) => http.post<{ users: Record<string, PublicDevice[]> }>("/securemsg/bundles/query", { user_ids }),
  newConversationId: () => http.post<{ conv_id: string }>("/securemsg/conversations/new-id"),
  send: (body: MessageBody) => http.post<{ id: string; expires_at: string }>("/securemsg/messages", body),
  fetch: (device_id: string) => http.post<{ items: InboxItemWire[] }>("/securemsg/inbox/fetch", { device_id }),
  ack: (device_id: string, delivery_ids: string[]) => http.post<{ deleted: number }>("/securemsg/inbox/ack", { device_id, delivery_ids }),
};
