/**
 * Navigation map. MVP tabs first; `later` entries are reserved routes for later waves (vault, workspaces, escrow...).
 * Feature tools come from src/lib/features.ts (generic screen at src/app/(app)/[feature], or a dedicated page).
 */
import { FEATURES, NAV_GROUPS, type NavGroup } from "./features";

export interface NavItem {
  href: string;
  label: string;
  status: "live" | "later";
  staffOnly?: boolean;
  description?: string;
}

export const MAIN_NAV: NavItem[] = [
  { href: "/home", label: "Home", status: "live" },
  { href: "/discover", label: "Discover", status: "live" },
  { href: "/requests", label: "Requests", status: "live" },
  { href: "/chats", label: "Chats & groups", status: "live" },
  { href: "/surveys", label: "Surveys & polls", status: "live" },
  { href: "/secure", label: "Secure messages", status: "live" },
  { href: "/business", label: "Startups & business", status: "live" },
  { href: "/notifications", label: "Notifications", status: "live" },
  { href: "/profile", label: "Profile", status: "live" },
  { href: "/reputation", label: "Reputation", status: "live", description: "Your rank, Radiants and awards" },
  { href: "/connect-ai", label: "Connect your AI", status: "live" },
  { href: "/settings", label: "Settings", status: "live" },
  { href: "/account-status", label: "Account status", status: "live" },
  { href: "/help", label: "Help", status: "live" },
  { href: "/moderation", label: "Moderation", status: "live", staffOnly: true },
  { href: "/support-queue", label: "Support queue", status: "live", staffOnly: true },
];

/** Tools nav, grouped (Discover, Groups, Research tools, Trust and deals, AI, Publishing, Settings). Built from
 * the feature registry in src/lib/features.ts; every entry has a real screen. */
export interface ToolNavGroup {
  group: NavGroup;
  items: (NavItem & { flagged?: boolean })[];
}
export const TOOL_NAV: ToolNavGroup[] = NAV_GROUPS.map((group) => ({
  group,
  items: FEATURES.filter((f) => f.group === group).map((f) => ({ href: `/${f.slug}`, label: f.label, status: "live" as const, description: f.description, flagged: f.flagged })),
})).filter((g) => g.items.length > 0);
