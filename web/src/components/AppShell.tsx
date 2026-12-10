"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "@/lib/auth/AuthProvider";
import { MAIN_NAV, visibleMainNav, visibleToolNav, type NavItem } from "@/lib/nav";
import { featureBySlug, probePath } from "@/lib/features";
import { tools } from "@/lib/api/tools";
import { account, notifications } from "@/lib/api";
import { ThemeToggle } from "./ThemeToggle";
import { AgoraMark } from "./AgoraMark";
import { MOTTO, MOTTO_EN, sectionFor } from "./ui";
import { Glyph } from "./Glyph";
import { ROUTE_GLYPHS } from "@/lib/glyphs";
import { useApi } from "@/lib/useApi";
import { useChatUnread } from "@/lib/useChatUnread";
import { OnboardingReminder } from "./OnboardingReminder";
import { isMock } from "@/lib/api/http";
import { saveReturnTo } from "@/lib/auth/returnTo";
import { isMessageKey, useT, type T } from "@/lib/i18n";
import { Shortcuts, OPEN_SHORTCUTS_EVENT } from "./a11y/Shortcuts";
import { SearchBox } from "./search/SearchBox";
import { LegalFooter } from "./help/LegalFooter";
import { BottomNav, MobileBar } from "./MobileNav";
import { NotAvailable } from "./NotAvailable";
import { useFeatures } from "@/lib/useFeatures";
import { channelOf, isEnabled, moduleForPath, releaseLabel, type FeatureSet } from "@/lib/release";

const TIER_LABEL = { secondary: "shell.tier.secondary", account: "shell.tier.account", staff: "shell.tier.staff" } as const;
/** Phone top-bar title of a screen outside the navigation (else the app name). */
function otherTitle(t: T, pathname: string): string {
  if (isCurrent(pathname, "/search")) return t("nav./search");
  if (isCurrent(pathname, "/join")) return "Join a group";
  return "Agora";
}
const isCurrent = (pathname: string, href: string) => pathname === href || pathname.startsWith(`${href}/`);
/** Main nav labels are translated by href ("nav./home"); items without a translation (and the tool groups) keep
 * their English label for now. */
const navLabel = (t: T, href: string, fallback: string) => {
  const key = `nav.${href}`;
  return isMessageKey(key) ? t(key) : fallback;
};

export function AppShell({ children }: { children: React.ReactNode }) {
  const { session, ready, signOut } = useAuth();
  const t = useT();
  const router = useRouter();
  const pathname = usePathname() ?? "";
  // Below 860px the sidebar is a slide-in drawer (audit Kimi M7); on wider screens it is always shown and this is inert.
  // The drawer is open for the page it was opened on, so navigating closes it.
  const [drawerOn, setDrawerOn] = useState<string | null>(null);
  const drawer = drawerOn === pathname;
  const setDrawer = useCallback((open: boolean) => setDrawerOn(open ? pathname : null), [pathname]);
  const menuBtn = useRef<HTMLButtonElement>(null);
  const closeBtn = useRef<HTMLButtonElement>(null);
  const closeDrawer = useCallback((restoreFocus = true) => {
    setDrawer(false);
    if (restoreFocus) menuBtn.current?.focus();
  }, [setDrawer]);
  const me = useApi(() => (session ? account.me() : Promise.resolve(undefined)), [session?.userId]);
  const unread = useApi(() => (session ? notifications.unreadCount().catch(() => 0) : Promise.resolve(0)), [session?.userId, pathname]);
  const chatUnread = useChatUnread(session?.userId, pathname);

  // What this member may use (GET /v1/features): navigation and the route guard below are built from it.
  const features = useFeatures();
  const toolNav = visibleToolNav(features.data);

  // Flagged features answer 404 "feature not enabled" when their AGORA_FLAG_* is off: hide their nav items too.
  const hidden = useApi(async () => {
    if (!session || !features.data) return [] as string[];
    const flagged = toolNav.flatMap((g) => g.items).filter((n) => n.flagged);
    const res = await Promise.all(flagged.map(async (n) => {
      const f = featureBySlug(n.href.slice(1));
      const list = f && probePath(f);
      return list && !(await tools.enabled(list)) ? n.href : null;
    }));
    return res.filter((x): x is string => x !== null);
  }, [session?.userId, features.data]);

  useEffect(() => {
    if (ready && !session) {
      saveReturnTo(window.location.pathname + window.location.search);
      router.replace("/signin");
    }
  }, [ready, session, router]);

  useEffect(() => {
    const m = me.data;
    if (!m) return;
    if (m.age_confirmed && m.onboarded) return;
    // Keep where the member was going (an invite link, a profile): the age check and onboarding return there.
    if (window.location.pathname !== "/home") saveReturnTo(window.location.pathname + window.location.search);
    router.replace(m.age_confirmed ? "/onboarding" : "/signin?step=age");
  }, [me.data, router]);

  useEffect(() => {
    if (!drawer) return;
    closeBtn.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") closeDrawer(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawer, closeDrawer]);

  if (!ready || !session) return <p className="centered muted">{t("shell.loading")}</p>;
  const isStaff = me.data?.roles.some((r) => r === "moderator" || r === "admin") ?? false;
  const section = sectionFor(pathname);
  // Route guard: a non-core screen opened directly (bookmark, typed URL) shows "not available yet" unless the
  // member may use its module. While the feature list loads, nothing of that screen is rendered (fail closed).
  const pageModule = moduleForPath(pathname);
  const routeAllowed = !pageModule || isEnabled(features.data, pageModule);
  const sectionHref = MAIN_NAV.find((n) => n.label === section?.label)?.href;

  return (
    <div className={drawer ? "shell drawer-open" : "shell"}>
      <a href="#main" className="skip-link">{t("shell.skip")}</a>
      <Shortcuts />
      <MobileBar title={sectionHref ? navLabel(t, sectionHref, section?.label ?? "") : section?.label ?? otherTitle(t, pathname)}
        open={drawer} onMenu={() => setDrawer(!drawer)} menuRef={menuBtn} />
      {drawer && <div className="drawer-backdrop" aria-hidden="true" onClick={() => closeDrawer()} />}
      <nav id="app-drawer" className="sidebar" aria-label={t("shell.mainNav")}>
        <div className="side-head">
          <button ref={closeBtn} type="button" className="icon-btn drawer-close" aria-label={t("shell.closeMenu")}
            onClick={() => closeDrawer()}>
            <span aria-hidden="true">×</span>
          </button>
          <Link href="/home" className="brand">
            <AgoraMark size={28} title="" className="mark" />
            <span className="word">Agora</span>
          </Link>
          <span className="motto-sm muted" lang="ja">{MOTTO}</span>
        </div>
        {(["primary", "secondary", "account", "staff"] as const).map((tier) => {
          const items = visibleMainNav(features.data, isStaff).filter((n) => (n.tier ?? "secondary") === tier);
          if (!items.length) return null;
          return (
            <ul key={tier} className={`nav nav-${tier}`} aria-label={tier === "primary" ? undefined : t(TIER_LABEL[tier])}>
              {items.map((n) => <NavLink key={n.href} n={n} pathname={pathname} features={features.data}
                label={navLabel(t, n.href, n.label)} unread={n.href === "/notifications" ? unread.data ?? 0 : n.href === "/chats" ? chatUnread : 0} />)}
            </ul>
          );
        })}
        {/* Tool groups fold away; only tools enabled for this member are listed, with their release state. */}
        {toolNav.map((g) => {
          const items = g.items.filter((n) => !hidden.data?.includes(n.href));
          if (!items.length) return null;
          const here = items.some((n) => isCurrent(pathname, n.href));
          return (
            <details key={`${g.group}-${here}`} className="nav-group" open={here}>
              <summary className="nav-heading">
                <span>{g.group}</span><span className="nav-count" aria-hidden="true">{items.length}</span>
              </summary>
              <ul className="nav nav-later">
                {items.map((n) => <NavLink key={n.href} n={n} pathname={pathname} features={features.data} label={n.label} unread={0} />)}
              </ul>
            </details>
          );
        })}
        <ul className="nav nav-all">
          <li>
            <Link href="/tools" aria-current={pathname === "/tools" ? "page" : undefined}>
              <NavGlyph href="/tools" /><span className="nav-label">{t("shell.allTools")}</span><span className="arrow" aria-hidden="true">→</span>
            </Link>
          </li>
        </ul>
        <div className="side-foot">
          <span className="motto-sm" lang="ja">{MOTTO}</span>
          <span className="small en">{MOTTO_EN}</span>
          {isMock() && <span className="tag drawer-only">{t("shell.mockData")}</span>}
          <span className="small muted signed-in">{t("shell.signedInAs", { name: me.data?.display_name ?? session.userId })}</span>
          <ThemeToggle />
          <button type="button" className="btn btn-sm btn-ghost" onClick={() => window.dispatchEvent(new Event(OPEN_SHORTCUTS_EVENT))}>{t("shell.shortcuts")}</button>
          <button type="button" className="btn btn-sm" onClick={signOut}>{t("shell.signOut")}</button>
        </div>
      </nav>
      <main id="main" className="main" tabIndex={-1}>
        <div className="topbar">
          <div className="crumbs lbl">
            <span>Agora</span>
            {section && <><span aria-hidden="true">/</span><span className="lbl-ink">{sectionHref ? navLabel(t, sectionHref, section.label) : section.label}</span></>}
          </div>
          <SearchBox compact />
          {isMock() && <span className="tag">{t("shell.mockData")}</span>}
        </div>
        <div className="content">
          <OnboardingReminder show={Boolean(me.data?.onboarding_deferred)} />
          {routeAllowed ? children : pageModule && !features.data && !features.error
            ? <p className="centered muted">{t("shell.loading")}</p> : <NotAvailable />}
        </div>
        <LegalFooter />
      </main>
      <BottomNav pathname={pathname} unread={unread.data ?? 0} chatUnread={chatUnread} />
    </div>
  );
}

/** The nav item's kanji (decorative: the visible label names the link). */
function NavGlyph({ href }: { href: string }) {
  const k = ROUTE_GLYPHS[href];
  return k ? <Glyph k={k} size="sm" className="nav-g" /> : <span className="nav-g" aria-hidden="true" />;
}

/** One nav link with its kanji, unread badge and release-state label (Labs, Alpha, Beta). */
function NavLink({ n, pathname, features, label, unread }: {
  n: NavItem; pathname: string; features: FeatureSet | undefined; label: string; unread: number;
}) {
  const t = useT();
  const stage = releaseLabel(channelOf(features, n.module));
  return (
    <li>
      <Link href={n.href} aria-current={isCurrent(pathname, n.href) ? "page" : undefined}>
        <NavGlyph href={n.href} />
        <span className="nav-label">{label}</span>
        {stage && <span className="tag tag-stage" data-stage={stage.toLowerCase()}>{stage}</span>}
        {unread > 0 && <span className="badge" aria-label={t("shell.unread", { n: unread })}>{unread}</span>}
      </Link>
    </li>
  );
}
