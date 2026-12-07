/**
 * Public runtime configuration.
 * Values come from window.__AGORA_CONFIG__ (injected by the root layout from the server's environment at request
 * time, so one Docker image works for any domain), falling back to NEXT_PUBLIC_* values inlined at build time.
 * Read lazily (getters) so the injected script is always in place before first use.
 */
export interface PublicConfig {
  apiUrl: string;
  mock: boolean;
  devAuth: boolean;
  oidcIssuer: string;
  oidcClientId: string;
  chatUrl: string;
  socialUrl: string;
  /** Show "Sign in with ORCID" only once the ORCID sign-in is registered (NEXT_PUBLIC_ORCID_SIGNIN=1). */
  orcidSignin: boolean;
}

declare global {
  interface Window {
    __AGORA_CONFIG__?: Partial<PublicConfig>;
  }
}

function flag(v: string | undefined): boolean {
  return v === "1" || v === "true";
}
const trim = (u: string) => u.replace(/\/$/, "");

/** Build-time values (Next inlines these literal references). Also used on the server for injection. */
export function envConfig(env: Record<string, string | undefined> = {
  NEXT_PUBLIC_API_URL: process.env.NEXT_PUBLIC_API_URL,
  NEXT_PUBLIC_API_MOCK: process.env.NEXT_PUBLIC_API_MOCK,
  NEXT_PUBLIC_DEV_AUTH: process.env.NEXT_PUBLIC_DEV_AUTH,
  NEXT_PUBLIC_OIDC_ISSUER: process.env.NEXT_PUBLIC_OIDC_ISSUER,
  NEXT_PUBLIC_OIDC_CLIENT_ID: process.env.NEXT_PUBLIC_OIDC_CLIENT_ID,
  NEXT_PUBLIC_CHAT_URL: process.env.NEXT_PUBLIC_CHAT_URL,
  NEXT_PUBLIC_ZULIP_URL: process.env.NEXT_PUBLIC_ZULIP_URL,
  NEXT_PUBLIC_SOCIAL_URL: process.env.NEXT_PUBLIC_SOCIAL_URL,
  NEXT_PUBLIC_MASTODON_URL: process.env.NEXT_PUBLIC_MASTODON_URL,
  NEXT_PUBLIC_ORCID_SIGNIN: process.env.NEXT_PUBLIC_ORCID_SIGNIN,
}): PublicConfig {
  return {
    apiUrl: trim(env.NEXT_PUBLIC_API_URL || "http://localhost:8000"),
    mock: flag(env.NEXT_PUBLIC_API_MOCK),
    devAuth: flag(env.NEXT_PUBLIC_DEV_AUTH),
    oidcIssuer: trim(env.NEXT_PUBLIC_OIDC_ISSUER || "http://localhost:8080/realms/agora"),
    oidcClientId: env.NEXT_PUBLIC_OIDC_CLIENT_ID || "agora-web",
    // infra/docker-compose.yml uses the ZULIP_/MASTODON_ names; both are accepted.
    chatUrl: trim(env.NEXT_PUBLIC_CHAT_URL || env.NEXT_PUBLIC_ZULIP_URL || "http://localhost:9991"),
    socialUrl: trim(env.NEXT_PUBLIC_SOCIAL_URL || env.NEXT_PUBLIC_MASTODON_URL || "http://localhost:3001"),
    orcidSignin: flag(env.NEXT_PUBLIC_ORCID_SIGNIN),
  };
}

function current(): PublicConfig {
  const base = envConfig();
  if (typeof window !== "undefined" && window.__AGORA_CONFIG__) return { ...base, ...window.__AGORA_CONFIG__ };
  return base;
}

export const config: PublicConfig = {
  get apiUrl() { return current().apiUrl; },
  get mock() { return current().mock; },
  get devAuth() { return current().devAuth; },
  get oidcIssuer() { return current().oidcIssuer; },
  get oidcClientId() { return current().oidcClientId; },
  get chatUrl() { return current().chatUrl; },
  get socialUrl() { return current().socialUrl; },
  get orcidSignin() { return current().orcidSignin; },
};
