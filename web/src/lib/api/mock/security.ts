/** Mock of services/agora/modules/security/router.py: a member with a password and an authenticator app, recovery
 * codes running low, no passkey yet, and three signed-in devices. Setup "succeeds" straight away in mock mode. */
type Res = { hit: false } | { hit: true; out: unknown; status?: number; error?: string };
const ok = (out: unknown): Res => ({ hit: true, out });
const err = (status: number, error: string): Res => ({ hit: true, out: null, status, error });
const ago = (h: number) => new Date(Date.now() - h * 3_600_000).toISOString();

interface Sess { id: string; device: string; started_at: string; last_active_at: string; current: boolean }
interface State { app: boolean; passkeys: number; codes: number | null; sessions: Sess[] }
const fresh = (): State => ({
  app: true, passkeys: 0, codes: 3,
  sessions: [
    { id: "s_here", device: "Agora on the web · Chat", started_at: ago(5), last_active_at: ago(0), current: true },
    { id: "s_phone", device: "Agora app", started_at: ago(72), last_active_at: ago(20), current: false },
    { id: "s_old", device: "Agora on the web", started_at: ago(400), last_active_at: ago(300), current: false },
  ],
});
let st = fresh();
export function resetSecurity(): void {
  st = fresh();
}

const ACTIONS: Record<string, string> = {
  totp: "CONFIGURE_TOTP", passkey: "webauthn-register-passwordless",
  "recovery-codes": "CONFIGURE_RECOVERY_AUTHN_CODES", password: "UPDATE_PASSWORD",
};

function overview() {
  const low = st.codes !== null && st.codes <= 3;
  const checkup = [
    { key: "password", done: true, title: "Your password is set", action: "password" },
    { key: "two_factor", done: st.app, title: "Turn on two-step sign-in with an authenticator app", action: "totp" },
    { key: "recovery_codes", done: st.codes !== null && !low,
      title: low ? `Only ${st.codes} recovery codes left: make a new set` : "Save your recovery codes somewhere safe", action: "recovery-codes" },
    { key: "passkey", done: st.passkeys > 0, title: "Add a passkey for faster, phishing-proof sign-in", action: "passkey" },
    { key: "sessions", done: st.sessions.length <= 5, title: "Review your signed-in devices", action: "sessions" },
    { key: "login_alerts", done: true, title: "Sign-in alerts are on", action: null },
  ];
  return {
    password: true, password_set_at: ago(24 * 90), authenticator_app: st.app, security_keys: 0, passkeys: st.passkeys,
    recovery_codes: st.codes !== null, recovery_codes_left: st.codes, two_factor: st.app,
    sessions_count: st.sessions.length, login_alerts: true, checkup,
  };
}

export function securityMock(method: string, path: string): Res {
  if (!path.startsWith("/security/")) return { hit: false };
  if (method === "GET" && path === "/security/overview") return ok(overview());
  if (method === "GET" && path === "/security/sessions") return ok({ items: st.sessions });
  if (method === "POST" && path === "/security/sign-out-everywhere") {
    const n = st.sessions.length;
    st.sessions = [];
    return ok({ ended: n, sign_in: "queued", revoked: { ai_connections: 0, agent_tokens: 0, push_devices: 0 },
      chat: "not_supported", feed: "not_supported" });
  }
  const s = /^\/security\/sessions\/([^/]+)$/.exec(path);
  if (s && method === "DELETE") {
    const id = decodeURIComponent(s[1]!);
    if (!st.sessions.some((x) => x.id === id)) return err(404, "session not found");
    st.sessions = st.sessions.filter((x) => x.id !== id);
    return ok({ ended: true });
  }
  const m = /^\/security\/setup\/([^/]+)$/.exec(path);
  if (m && method === "GET") {
    const action = ACTIONS[m[1]!];
    if (!action) return err(422, "unknown method");
    if (m[1] === "totp") st.app = true;
    if (m[1] === "passkey") st.passkeys += 1;
    if (m[1] === "recovery-codes") st.codes = 10;
    return ok({ method: m[1], action, url: "/settings?security=updated#security" });
  }
  return { hit: false };
}
