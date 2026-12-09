/**
 * OIDC Authorization Code + PKCE against Keycloak (public client, no secret in the browser).
 * Endpoints follow Keycloak's layout under the issuer: /protocol/openid-connect/{auth,token,logout}.
 */
import { config } from "@/lib/config";
import { codeChallenge, randomString } from "./pkce";
import { setSession, type Session } from "./session";
import { sessionFromTokens, tokenEndpoint } from "./tokens";

const PENDING = "agora.oidc.pending";

export function redirectUri(): string {
  return `${window.location.origin}/auth/callback`;
}

export async function buildAuthorizeUrl(opts: { idpHint?: string } = {}): Promise<string> {
  const verifier = randomString(48);
  const state = randomString(16);
  const challenge = await codeChallenge(verifier);
  window.sessionStorage.setItem(PENDING, JSON.stringify({ verifier, state }));
  const p = new URLSearchParams({
    client_id: config.oidcClientId,
    response_type: "code",
    scope: "openid profile email",
    redirect_uri: redirectUri(),
    state,
    code_challenge: challenge,
    code_challenge_method: "S256",
  });
  if (opts.idpHint) p.set("kc_idp_hint", opts.idpHint);
  return `${config.oidcIssuer}/protocol/openid-connect/auth?${p.toString()}`;
}

function decodeJwtSub(token: string): string {
  const part = token.split(".")[1];
  if (!part) return "";
  try {
    const json = JSON.parse(atob(part.replace(/-/g, "+").replace(/_/g, "/"))) as { sub?: string };
    return json.sub ?? "";
  } catch {
    return "";
  }
}

export async function completeLogin(search: URLSearchParams, fetchImpl: typeof fetch = fetch): Promise<Session> {
  const raw = window.sessionStorage.getItem(PENDING);
  window.sessionStorage.removeItem(PENDING);
  if (!raw) throw new Error("No sign-in in progress.");
  const pending = JSON.parse(raw) as { verifier: string; state: string };
  const err = search.get("error");
  if (err) throw new Error(search.get("error_description") ?? err);
  if (search.get("state") !== pending.state) throw new Error("Sign-in state mismatch.");
  const code = search.get("code");
  if (!code) throw new Error("Missing authorization code.");
  const res = await fetchImpl(tokenEndpoint(), {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      client_id: config.oidcClientId,
      code,
      redirect_uri: redirectUri(),
      code_verifier: pending.verifier,
    }).toString(),
  });
  if (!res.ok) throw new Error("Token exchange failed.");
  const tok = (await res.json()) as {
    access_token: string; expires_in?: number; id_token?: string; refresh_token?: string; refresh_expires_in?: number;
  };
  // Keep the refresh token (audit H7): access tokens last 5 minutes and auth/tokens.ts renews them.
  const session: Session = sessionFromTokens(tok, decodeJwtSub(tok.access_token));
  setSession(session);
  return session;
}

export function logoutUrl(idToken?: string): string {
  const p = new URLSearchParams({ client_id: config.oidcClientId, post_logout_redirect_uri: `${window.location.origin}/signin` });
  if (idToken) p.set("id_token_hint", idToken);
  return `${config.oidcIssuer}/protocol/openid-connect/logout?${p.toString()}`;
}
