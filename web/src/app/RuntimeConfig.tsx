import { headers } from "next/headers";
import { connection } from "next/server";
import { envConfig } from "@/lib/config";

/**
 * Injects the server's runtime NEXT_PUBLIC_* environment into the page (see src/lib/config.ts).
 * Only public values are read here; nothing secret may be added.
 */
export async function RuntimeConfig() {
  await connection(); // read env per request, not at build time
  const env = process.env;
  const cfg = envConfig({
    NEXT_PUBLIC_API_URL: env["NEXT_PUBLIC_API_URL"],
    NEXT_PUBLIC_API_MOCK: env["NEXT_PUBLIC_API_MOCK"],
    NEXT_PUBLIC_DEV_AUTH: env["NEXT_PUBLIC_DEV_AUTH"],
    NEXT_PUBLIC_OIDC_ISSUER: env["NEXT_PUBLIC_OIDC_ISSUER"],
    NEXT_PUBLIC_OIDC_CLIENT_ID: env["NEXT_PUBLIC_OIDC_CLIENT_ID"],
    NEXT_PUBLIC_CHAT_URL: env["NEXT_PUBLIC_CHAT_URL"],
    NEXT_PUBLIC_ZULIP_URL: env["NEXT_PUBLIC_ZULIP_URL"],
    NEXT_PUBLIC_SOCIAL_URL: env["NEXT_PUBLIC_SOCIAL_URL"],
    NEXT_PUBLIC_MASTODON_URL: env["NEXT_PUBLIC_MASTODON_URL"],
    NEXT_PUBLIC_ORCID_SIGNIN: env["NEXT_PUBLIC_ORCID_SIGNIN"],
  });
  // Nonce from src/proxy.ts: without it the strict CSP blocks this inline script.
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  const json = JSON.stringify(cfg).replace(/</g, "\\u003c");
  return <script id="agora-config" nonce={nonce} dangerouslySetInnerHTML={{ __html: `window.__AGORA_CONFIG__=${json};` }} />;
}
