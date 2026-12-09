/**
 * Navigation map (Kimi V1 plan Phase 2 item 7; agora-ui-redesign-v1.md information architecture).
 *
 * Tier 1 (`primary`): the five daily workflows, always shown (desktop sidebar top, mobile bottom bar).
 * Tier 2 (`secondary`): other destinations; an entry with a `module` is shown only when GET /v1/features lists it.
 * Tier 3: tools (src/lib/features.ts), search-first through /tools, each shown only when its module is enabled and
 * labelled with its release state (Labs, Alpha, Beta). `account` and `staff` entries sit at the bottom.
 * Navigation is never a release endorsement: the server answers 404 for anything not enabled for the member.
 */
import { FEATURES, NAV_GROUPS, type NavGroup } from "./features";
import { isEnabled, type FeatureSet } from "./release";

export type NavTier = "primary" | "secondary" | "account" | "staff";
export interface NavItem {
  href: string;
  label: string;
  status: "live" | "later";
  tier?: NavTier;
  /** Backend module the destination needs (absent: a core page). */
  module?: string;
  staffOnly?: boolean;
  description?: string;
}

export const MAIN_NAV: NavItem[] = [
  { href: "/home", label: "Home", status: "live", tier: "primary" },
  { href: "/discover", label: "Discover", status: "live", tier: "primary" },
  { href: "/requests", label: "Requests", status: "live", tier: "primary" },
  { href: "/chats", label: "Chats & groups", status: "live", tier: "primary" },
  { href: "/notifications", label: "Notifications", status: "live", tier: "primary" },
  { href: "/profile", label: "Profile", status: "live", tier: "secondary" },
  { href: "/surveys", label: "Surveys & polls", status: "live", tier: "secondary", module: "surveys" },
  { href: "/secure", label: "Secure messages", status: "live", tier: "secondary", module: "securemsg" },
  { href: "/business", label: "Startups & business", status: "live", tier: "secondary", module: "business" },
  { href: "/reputation", label: "Reputation", status: "live", tier: "secondary", module: "reputation", description: "Your rank, Radiants and awards" },
  { href: "/connect-ai", label: "Connect your AI", status: "live", tier: "secondary", module: "byoagent" },
  { href: "/settings", label: "Settings", status: "live", tier: "account" },
  { href: "/account-status", label: "Account status", status: "live", tier: "account" },
  { href: "/help", label: "Help", status: "live", tier: "account" },
  { href: "/moderation", label: "Moderation", status: "live", tier: "staff", staffOnly: true },
  { href: "/support-queue", label: "Support queue", status: "live", tier: "staff", staffOnly: true },
];

export const PRIMARY_NAV = MAIN_NAV.filter((n) => n.tier === "primary");

/** Main-nav entries this member may see, in order (primary first). */
export function visibleMainNav(set: FeatureSet | undefined, isStaff: boolean): NavItem[] {
  return MAIN_NAV.filter((n) => (!n.staffOnly || isStaff) && isEnabled(set, n.module));
}

/** Tools nav, grouped (Discover, Groups, Research tools, Trust and deals, AI, Publishing, Settings). Built from
 * the feature registry in src/lib/features.ts; every entry has a real screen. */
export interface ToolNavGroup {
  group: NavGroup;
  items: (NavItem & { flagged?: boolean; module: string })[];
}
export const TOOL_NAV: ToolNavGroup[] = NAV_GROUPS.map((group) => ({
  group,
  items: FEATURES.filter((f) => f.group === group).map((f) => ({ href: `/${f.slug}`, label: f.label, status: "live" as const, description: f.description, flagged: f.flagged, module: f.module })),
})).filter((g) => g.items.length > 0);

/** Tool groups with only the tools this member may use (empty groups dropped). */
export function visibleToolNav(set: FeatureSet | undefined): ToolNavGroup[] {
  return TOOL_NAV.map((g) => ({ ...g, items: g.items.filter((n) => isEnabled(set, n.module)) })).filter((g) => g.items.length > 0);
}
