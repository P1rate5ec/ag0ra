import type { NextConfig } from "next";
import { staticSecurityHeaders } from "./src/lib/security/headers";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  // Non-CSP security headers on every response, static files included. The CSP itself is per request (src/proxy.ts).
  // The feed engine's own "View source code" link (SOURCE_BASE_URL, infra/docker-compose.yml) may carry /tree/<tag>.
  async redirects() {
    return [{ source: "/licences/feed/:path*", destination: "/licences#feed", permanent: false }];
  },
  async headers() {
    return [{ source: "/:path*", headers: staticSecurityHeaders(process.env.NODE_ENV === "production") }];
  },
};

export default nextConfig;
