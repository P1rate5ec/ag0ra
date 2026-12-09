/** Mock of GET /v1/features. Default: the launch manifest (services/agora/release_manifest.json, core only), so mock
 * mode shows the product members get. Tests (and demos) can switch modules on with setMockFeatures. */
import type { Channel, FeatureSet } from "../features";
import { getSession, sessionRoles } from "@/lib/auth/session";

export const LAUNCH_CORE = ["account", "bridge", "chat", "chatfilter", "feed", "governance", "groups", "integrations", "matching",
  "meet", "moderation", "notifications", "profile", "reconcile", "requests", "search", "security", "staffaudit",
  "support", "tripwire"] as const;

let extra: Record<string, Channel> = {};
export function setMockFeatures(modules: Record<string, Channel>): void {
  extra = { ...modules };
}
export function resetFeatures(): void {
  extra = {};
}
export function mockFeatures(roles: string[] = sessionRoles(getSession())): FeatureSet {
  const modules: Record<string, Channel> = Object.fromEntries(LAUNCH_CORE.map((m) => [m, "core" as Channel]));
  return { modules: { ...modules, ...extra }, staff: roles.some((r) => r === "admin" || r === "moderator") };
}
