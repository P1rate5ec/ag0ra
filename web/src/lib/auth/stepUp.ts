/** Fresh sign-in helpers shared by the vault key change (reauth) and staff tools (third-pass audit N10).
 *
 * The API keeps admin/moderator powers only when the token shows a second factor and a sign-in under 12 hours old
 * (services/agora/core/auth.py staff_step_up_ok); otherwise a staff route answers 403 like for any member. The web app
 * cannot tell those apart from the answer, so it uses the session: a 403 on a staff route for someone whose sign-in
 * carries a staff role means "step up" (sign in again; the realm asks staff for their passkey or authenticator code
 * on every sign-in, infra/keycloak/agora-realm.json agoraStaffMfaNote). */
import { ApiError } from "@/lib/api/http";
import { buildAuthorizeUrl } from "./oidc";
import { saveReturnTo } from "./returnTo";
import { getSession, sessionRoles } from "./session";

const STAFF = ["admin", "moderator"];

/** The signed-in person's identity token names a staff role (whether or not the API grants it right now). */
export function isStaffSession(): boolean {
  return sessionRoles(getSession()).some((r) => STAFF.includes(r));
}

/** A 403 from a staff route for a staff member: the API withheld the role, a two-step sign-in brings it back. */
export function needsStaffStepUp(e: unknown): boolean {
  return e instanceof ApiError && e.status === 403 && isStaffSession();
}

/** Send the person to Keycloak to sign in again (max_age=0 and prompt=login force a fresh sign-in, with the second
 * factor for staff). The current page is saved first, so sign-in brings them back to it (review R4). */
export async function startFreshSignIn(): Promise<void> {
  saveReturnTo(window.location.pathname + window.location.search + window.location.hash);
  const target = new URL(await buildAuthorizeUrl());
  target.searchParams.set("max_age", "0");
  target.searchParams.set("prompt", "login");
  window.location.assign(target.toString());
}

export const STAFF_STEP_UP_TEXT = "Staff tools need a recent two-step sign-in (your passkey, security key or "
  + "authenticator app, within the last 12 hours). Sign in again to continue.";
