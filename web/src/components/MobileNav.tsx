"use client";
/**
 * Mobile shell (audit Kimi M7): a fixed 56px top bar (menu button, page title, search) and a fixed 56px bottom bar
 * with the five daily destinations. Everything else (the full main nav, every tool group, theme, shortcuts, sign-out)
 * stays in the sidebar, which the shell turns into a slide-in drawer below 860px. Both bars are hidden by CSS on
 * wider screens, where the sidebar is always visible.
 */
import Link from "next/link";
import type { RefObject } from "react";
import { Glyph } from "./Glyph";
import { ROUTE_GLYPHS } from "@/lib/glyphs";
import { isMessageKey, useT, type MessageKey } from "@/lib/i18n";

/** The five primary destinations (redesign Tier 1). Labels are short so they fit five across at 320px. */
export const BOTTOM_NAV: { href: string; label: MessageKey }[] = [
  { href: "/home", label: "nav./home" },
  { href: "/discover", label: "nav./discover" },
  { href: "/requests", label: "nav./requests" },
  { href: "/chats", label: "shell.tabChats" },
  { href: "/notifications", label: "shell.tabAlerts" },
];

const isCurrent = (pathname: string, href: string) => pathname === href || pathname.startsWith(`${href}/`);

export function MobileBar({ title, open, onMenu, menuRef }: {
  title: string; open: boolean; onMenu: () => void; menuRef: RefObject<HTMLButtonElement | null>;
}) {
  const t = useT();
  return (
    <header className="mobile-bar">
      <button ref={menuRef} type="button" className="icon-btn" aria-label={t("shell.menu")} aria-expanded={open}
        aria-controls="app-drawer" onClick={onMenu}>
        <span className="burger" aria-hidden="true"><span /><span /><span /></span>
      </button>
      <span className="mobile-title">{title}</span>
      <Link href="/search" className="icon-btn" aria-label={t("nav./search")}>
        <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
          <circle cx="8.5" cy="8.5" r="5.5" fill="none" stroke="currentColor" strokeWidth="2" />
          <path d="M12.5 12.5 L17 17" stroke="currentColor" strokeWidth="2" strokeLinecap="square" />
        </svg>
      </Link>
    </header>
  );
}

export function BottomNav({ pathname, unread, chatUnread = 0 }: { pathname: string; unread: number; chatUnread?: number }) {
  const t = useT();
  return (
    <nav className="bottom-nav" aria-label={t("shell.primaryNav")}>
      <ul>
        {BOTTOM_NAV.map((n) => {
          const k = ROUTE_GLYPHS[n.href];
          const label = isMessageKey(n.label) ? t(n.label) : n.href;
          const count = n.href === "/notifications" ? unread : n.href === "/chats" ? chatUnread : 0;
          const showDot = count > 0;
          return (
            <li key={n.href}>
              <Link href={n.href} aria-current={isCurrent(pathname, n.href) ? "page" : undefined}
                aria-label={showDot ? `${label}, ${t("shell.unread", { n: count })}` : undefined}>
                <span className="tab-icon">
                  {k ? <Glyph k={k} size="md" /> : null}
                  {showDot && <span className="tab-dot" aria-hidden="true" />}
                </span>
                <span className="tab-label">{label}</span>
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
