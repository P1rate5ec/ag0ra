// Matches services/agora/modules/security/router.py.
import { http } from "./http";

export type SetupMethod = "totp" | "passkey" | "recovery-codes" | "password";

export interface CheckupItem {
  key: string;
  done: boolean;
  title: string;
  /** A setup method, "sessions" (review devices) or null. */
  action: SetupMethod | "sessions" | null;
}

export interface SecurityOverview {
  password: boolean;
  password_set_at: string | null;
  authenticator_app: boolean;
  security_keys: number;
  passkeys: number;
  recovery_codes: boolean;
  recovery_codes_left: number | null;
  two_factor: boolean;
  sessions_count: number;
  /** True only while Agora actually receives sign-in events (audit N16). */
  login_alerts: boolean;
  checkup: CheckupItem[];
}

export interface SignedInSession {
  id: string;
  device: string;
  started_at: string | null;
  last_active_at: string | null;
  current: boolean;
}

export interface SetupLink { method: SetupMethod; action: string; url: string }

export const security = {
  overview: () => http.get<SecurityOverview>("/security/overview"),
  sessions: async () => (await http.get<{ items: SignedInSession[] }>("/security/sessions")).items,
  endSession: (id: string) => http.del<{ ended: boolean }>(`/security/sessions/${encodeURIComponent(id)}`),
  /** Ends every sign-in session and revokes AI connections, agent tokens and push registrations (audit N6).
   *  `ended` is null while the sign-in service is unreachable (the logout is queued and retried). */
  signOutEverywhere: () => http.post<SignOutEverywhere>("/security/sign-out-everywhere"),
  setup: (method: SetupMethod) => http.get<SetupLink>(`/security/setup/${method}`),
};

export interface SignOutEverywhere {
  ended: number | null;
  sign_in: "queued" | "no_sign_in_account";
  revoked: { ai_connections: number; agent_tokens: number; push_devices: number };
  chat: "queued" | "not_supported" | "no_account";
  feed: "queued" | "not_supported" | "no_account";
}
