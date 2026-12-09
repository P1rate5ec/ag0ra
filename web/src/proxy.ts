/**
 * Per-request Content-Security-Policy with a fresh nonce (Next.js 16 "proxy", formerly middleware).
 * Next.js reads the nonce from the request's CSP header and stamps it on its scripts; our own inline script
 * (RuntimeConfig) reads it from `x-nonce`. See src/lib/security/headers.ts and docs/security/WEB_CLIENT.md.
 */
import { NextResponse, type NextRequest } from "next/server";
import { buildCsp, connectOriginsFromEnv, makeNonce, mediaOriginsFromEnv, staticSecurityHeaders } from "@/lib/security/headers";

export function proxy(request: NextRequest): NextResponse {
  const nonce = makeNonce();
  const env = process.env;
  const dev = env["NODE_ENV"] === "development";
  const csp = buildCsp({ nonce, dev, connectOrigins: connectOriginsFromEnv(env), mediaOrigins: mediaOriginsFromEnv(env) });

  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set("Content-Security-Policy", csp);

  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set("Content-Security-Policy", csp);
  for (const { key, value } of staticSecurityHeaders(env["NODE_ENV"] === "production")) response.headers.set(key, value);
  return response;
}

export const config = {
  matcher: [
    {
      // Pages only: static files get the non-CSP headers from next.config.ts.
      source: "/((?!api|_next/static|_next/image|favicon.ico|.*\\.(?:png|svg|ico|webmanifest|txt|woff2?)$).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};
