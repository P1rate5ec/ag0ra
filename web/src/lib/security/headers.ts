/**
 * Content-Security-Policy and other security response headers (OPSEC P0-5, SEC-014/SEC-015).
 *
 * The CSP is per request: src/proxy.ts makes a fresh nonce for every page and Next.js stamps it on its own scripts
 * (and on ours via the `x-nonce` request header, see src/app/RuntimeConfig.tsx). 'strict-dynamic' lets those trusted
 * scripts load the app's chunks; no host allow-list, no 'unsafe-inline' and (outside `next dev`) no 'unsafe-eval'
 * for scripts. Pure functions so they can be unit tested; docs/security/WEB_CLIENT.md says how to verify in a browser.
 */
import { envConfig } from "../config";

export interface CspOptions {
  nonce: string;
  /** `next dev` needs 'unsafe-eval' (React dev stack traces) and inline dev styles. */
  dev: boolean;
  /** Extra origins the browser may fetch() from: the API, the OIDC issuer, the social server. */
  connectOrigins: string[];
  /** Origins photos and videos in posts load from (the feed's media host). Images only: never scripts or fetch. */
  mediaOrigins?: string[];
}

/** Origin of a URL (scheme://host[:port]), or null when it is not an http(s) URL. Paths are dropped on purpose. */
export function originOf(url: string | undefined): string | null {
  if (!url) return null;
  try {
    const u = new URL(url);
    return u.protocol === "https:" || u.protocol === "http:" ? u.origin : null;
  } catch {
    return null;
  }
}

/** Origins the web app calls from the browser, read from the runtime NEXT_PUBLIC_* env (same source as RuntimeConfig). */
export function connectOriginsFromEnv(env: Record<string, string | undefined>): string[] {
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
  });
  // The chat app is only linked to (new tab), never fetched, so it is not in connect-src. The feed engine is not
  // either (audit Kimi M9): the browser reads the feed through the Agora API only.
  const out = [cfg.apiUrl, cfg.oidcIssuer].map(originOf).filter((o): o is string => o !== null);
  return [...new Set(out)];
}

/** Where post photos load from: the feed server, plus NEXT_PUBLIC_FEED_MEDIA_URL when its files sit on a separate
 * host (object storage or a CDN). */
export function mediaOriginsFromEnv(env: Record<string, string | undefined>): string[] {
  const out = [env["NEXT_PUBLIC_SOCIAL_URL"] ?? env["NEXT_PUBLIC_MASTODON_URL"], env["NEXT_PUBLIC_FEED_MEDIA_URL"]]
    .map(originOf).filter((o): o is string => o !== null);
  return [...new Set(out)];
}

/** A fresh, unguessable nonce: 128 random bits, base64. */
export function makeNonce(): string {
  const b = globalThis.crypto.getRandomValues(new Uint8Array(16));
  let s = "";
  for (const x of b) s += String.fromCharCode(x);
  return btoa(s);
}

export function buildCsp({ nonce, dev, connectOrigins, mediaOrigins = [] }: CspOptions): string {
  const n = `'nonce-${nonce}'`;
  const directives: Record<string, string[]> = {
    "default-src": ["'self'"],
    "script-src": ["'self'", n, "'strict-dynamic'", ...(dev ? ["'unsafe-eval'"] : [])],
    // <style> elements: our stylesheets plus Next's nonce-stamped inline styles. In dev, Next/HMR inject <style> tags
    // without a nonce, so dev allows inline elements (a nonce in the list would make browsers ignore 'unsafe-inline').
    "style-src-elem": dev ? ["'self'", "'unsafe-inline'"] : ["'self'", n],
    // style="" attributes (React `style` props) cannot carry a nonce. Inline style attributes cannot run script.
    "style-src-attr": ["'unsafe-inline'"],
    "style-src": dev ? ["'self'", "'unsafe-inline'"] : ["'self'", n],
    "img-src": ["'self'", "data:", "blob:", ...mediaOrigins],
    "font-src": ["'self'", "data:"],
    "connect-src": ["'self'", ...connectOrigins],
    "media-src": ["'self'", "blob:", ...mediaOrigins],
    "worker-src": ["'self'", "blob:"],
    "manifest-src": ["'self'"],
    "frame-src": ["'none'"],
    "object-src": ["'none'"],
    "base-uri": ["'none'"],
    "form-action": ["'self'"],
    "frame-ancestors": ["'none'"],
  };
  const parts = Object.entries(directives).map(([k, v]) => `${k} ${v.join(" ")}`);
  // Upgrade http subresources to https in production, unless the deployment itself points at plain-http origins
  // (a local `next start` against http://localhost:8000), which the upgrade would break.
  if (!dev && connectOrigins.every((o) => o.startsWith("https:"))) parts.push("upgrade-insecure-requests");
  return parts.join("; ");
}

/**
 * Headers for every response (pages and static files). Video calls open Jitsi in a new tab, so no Agora page needs
 * the camera or microphone: both are denied here. If calls are ever embedded, allow them only on that route.
 */
export function staticSecurityHeaders(production: boolean): { key: string; value: string }[] {
  const h = [
    { key: "Referrer-Policy", value: "no-referrer" },
    { key: "X-Content-Type-Options", value: "nosniff" },
    { key: "X-Frame-Options", value: "DENY" },
    { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
    { key: "Cross-Origin-Resource-Policy", value: "same-origin" },
    {
      key: "Permissions-Policy",
      value: "camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), hid=(), "
        + "midi=(), display-capture=()",
    },
  ];
  if (production) h.push({ key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains" });
  return h;
}
