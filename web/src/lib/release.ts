/**
 * Release state on the client (Kimi V1 plan Phase 2 items 7 and 10; third-pass N3). The server decides what each
 * member may use (services/agora/core/release.py) and answers 404 for everything else; the client only mirrors it:
 * navigation shows enabled modules, unreleased screens show "not available yet", and labs/alpha/beta tools carry a
 * release-state label. Nothing here grants access.
 */
import { featureBySlug } from "./features";
import type { Channel, FeatureSet } from "./api/features";

export type { Channel, FeatureSet };

/** Dedicated pages that belong to a non-core module (registry screens map through src/lib/features.ts). */
export const PAGE_MODULES: Record<string, string> = {
  "/business": "business",
  "/surveys": "surveys",
  "/secure": "securemsg",
  "/reputation": "reputation",
  "/connect-ai": "byoagent",
  "/escrow": "escrow",
  "/vault": "vault",
  "/idea-market": "ideamarket",
  "/tickles": "tickles",
  "/cold-read": "coldread",
  "/desk": "frontdesk",
};

/** The backend module a path needs, or undefined for core pages (home, discover, requests, chats, settings...). */
export function moduleForPath(pathname: string): string | undefined {
  for (const [href, mod] of Object.entries(PAGE_MODULES)) {
    if (pathname === href || pathname.startsWith(`${href}/`)) return mod;
  }
  const slug = pathname.split("/")[1] ?? "";
  return slug ? featureBySlug(slug)?.module : undefined;
}

/** Whether `module` is usable by this member. No module = a core page. Unknown state (still loading) = false. */
export function isEnabled(set: FeatureSet | undefined, module: string | undefined): boolean {
  if (!module) return true;
  return !!set && module in set.modules;
}

/** Release-state label for a tool: core/ga features have none. */
export function releaseLabel(ch: Channel | undefined): "Labs" | "Alpha" | "Beta" | null {
  if (ch === "labs") return "Labs";
  if (ch === "alpha") return "Alpha";
  if (ch === "beta") return "Beta";
  return null;
}

export function channelOf(set: FeatureSet | undefined, module: string | undefined): Channel | undefined {
  return module && set ? set.modules[module] : undefined;
}
