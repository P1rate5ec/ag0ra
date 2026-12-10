// Matches services/agora/modules/account/router.py. `onboarded` comes from GET /profile/me (onboarding.completed);
// roles come from the token (the API reads them from the token too) plus is_admin.
import { http } from "./http";
import { getSession, sessionRoles } from "@/lib/auth/session";

export interface AccountWire {
  user_id: string;
  email: string | null;
  display_name: string;
  orcid: string | null;
  status: string;
  adult_confirmed: boolean;
  age_checked?: boolean;
  is_admin: boolean;
  is_agent: boolean;
  zulip_user_id: string | null;
  mastodon_account_id: string | null;
  provisioning?: { zulip: string; mastodon: string };
  /** Set while the account is deactivated (also during a scheduled deletion). */
  deactivated_at?: string | null;
  /** When a requested deletion happens (30 days after the request); null when none is scheduled. */
  deletion_scheduled_at?: string | null;
}

export interface Me {
  user_id: string;
  display_name: string;
  email?: string | null;
  roles: string[];
  /** Passed the one-time sign-up age check. */
  age_confirmed: boolean;
  /** 18 or older: may use paid, payment, escrow and contract features. */
  is_adult: boolean;
  /** Done with onboarding, or chose "I'll finish this later" (then `onboarding_deferred`): the app stops sending
   * them to /onboarding. */
  onboarded: boolean;
  /** Chose "I'll finish this later": a reminder offers to continue. */
  onboarding_deferred?: boolean;
  zulip_user_id?: string | null;
  orcid?: string | null;
}

async function me(): Promise<Me> {
  // Sequential on purpose: the first authenticated request creates the member's row, and two parallel first
  // requests race to insert it (docs/DEFECTS.md LIVE-050).
  const a = await http.get<AccountWire>("/account/me");
  const checked = a.age_checked ?? a.adult_confirmed;
  // The profile routes refuse (403) a member who has not done the one-time age check yet, so do not ask: they are
  // not onboarded either way, and the refused request only showed up as a failed request on the sign-in screen.
  const prof = checked
    ? await http.get<{ onboarding?: { completed: boolean; needs_onboarding?: boolean; deferred?: boolean } }>("/profile/me")
      .catch(() => undefined)
    : undefined;
  const ob = prof?.onboarding;
  const roles = new Set(sessionRoles(getSession()));
  if (a.is_admin) roles.add("admin");
  return {
    user_id: a.user_id, display_name: a.display_name, email: a.email, roles: [...roles],
    age_confirmed: checked, is_adult: a.adult_confirmed, onboarded: ob ? (ob.needs_onboarding === undefined ? ob.completed : !ob.needs_onboarding) : false,
    onboarding_deferred: Boolean(ob?.deferred), zulip_user_id: a.zulip_user_id,
    orcid: a.orcid,
  };
}

export interface FeedLinkStatus { linked: boolean; account_id: string | null; status: string }

/** Reasons the browser callback can send back as `?feed=error&reason=...` (services/agora/modules/account/feedlink.py). */
export const FEED_LINK_REASONS: Record<string, string> = {
  invalid_state: "That link expired or was already used. Please start again.",
  expired: "That took too long. Please start again.",
  denied: "You chose not to connect your feed. You can connect any time.",
  no_code: "The feed did not send back a confirmation. Please try again.",
  not_allowed: "This account cannot connect a feed.",
  no_email: "Your account has no e-mail address yet, so the feed cannot be matched to it.",
  exchange_failed: "We could not finish connecting just now. Please try again in a moment.",
  account_mismatch: "The feed account uses a different e-mail address than your Agora account.",
  already_linked: "That feed account is already connected to another member.",
};

export const feedLink = {
  status: () => http.get<FeedLinkStatus>("/account/feed/link"),
  /** Returns the address to send the browser to; the member approves there and is sent back to the web root. */
  start: () => http.post<{ authorize_url: string; expires_in: number }>("/account/feed/link"),
};

export const account = {
  me,
  /** One-time age check: the server keeps only the outcome, never the date (YYYY-MM-DD). */
  confirmAge: async (birthDate: string) => {
    await http.post<{ age_checked: boolean; adult_confirmed: boolean }>("/account/confirm-age", { birth_date: birthDate });
    return me();
  },
  /** Full data export (privacy promise). Returns a JSON bundle. */
  exportData: () => http.post<Record<string, unknown>>("/account/export"),
  deleteAccount: () => http.del<{ deleted: boolean }>("/account/me"),
};
