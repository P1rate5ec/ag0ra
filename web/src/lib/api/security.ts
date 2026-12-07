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
  signOutEverywhere: () => http.post<{ ended: number }>("/security/sign-out-everywhere"),
  setup: (method: SetupMethod) => http.get<SetupLink>(`/security/setup/${method}`),
};
