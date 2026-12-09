"use client";
import type { ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { MAIN_NAV, TOOL_NAV } from "@/lib/nav";
import { GLYPHS, GROUP_GLYPHS, ROUTE_GLYPHS, glyphForPath, statusGlyph, type GlyphName } from "@/lib/glyphs";
import { Glyph } from "./Glyph";

export function Avatar({ name, large }: { name: string; large?: boolean }) {
  const initials = name.split(/\s+/).filter((w) => /^\p{L}/u.test(w)).slice(0, 2).map((w) => w[0]?.toUpperCase()).join("");
  return (
    <span className={`avatar${large ? " avatar-lg" : ""}`} aria-hidden="true">
      {initials || "?"}
    </span>
  );
}

export function Tags({ items, label }: { items: string[]; label: string }) {
  if (!items.length) return null;
  return (
    <ul className="row" aria-label={label} style={{ listStyle: "none", padding: 0, margin: 0 }}>
      {items.map((t) => (
        <li key={t} className="tag">{t}</li>
      ))}
    </ul>
  );
}

export const MOTTO = "アイデアの自由市場";
export const MOTTO_EN = "The free market of ideas";

export interface Section { n: string; label: string; glyph?: GlyphName }

/** The nav section a path belongs to: a numbered main tab, or a tools group (glyphs from lib/glyphs.ts). */
export function sectionFor(pathname: string, title?: string): Section | null {
  const under = (href: string) => pathname === href || pathname.startsWith(`${href}/`);
  let i = title ? MAIN_NAV.findIndex((n) => n.label === title) : -1;
  if (i < 0) i = MAIN_NAV.findIndex((n) => under(n.href));
  if (i >= 0) {
    const n = MAIN_NAV[i]!;
    return { n: String(i + 1).padStart(2, "0"), label: n.label, glyph: ROUTE_GLYPHS[n.href] };
  }
  if (under("/tools")) return { n: "·", label: "All tools", glyph: ROUTE_GLYPHS["/tools"] };
  const g = TOOL_NAV.find((t) => t.items.some((it) => under(it.href)));
  return g ? { n: "·", label: g.group, glyph: glyphForPath(pathname) ?? GROUP_GLYPHS[g.group] } : null;
}

/** Page title block: a section rule ("02 · DISCOVER ——— 探"), a light large title, the lead line and actions. */
export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: string; actions?: ReactNode }) {
  const section = sectionFor(usePathname() ?? "", title);
  return (
    <header className="page-header">
      {section && (
        <div className="rule" aria-hidden="true">
          <span className="rule-label" data-n={section.n} data-label={section.label} />
          <span className="line" />
          {section.glyph && <span className="rule-glyph" title={`${GLYPHS[section.glyph].kanji}: ${GLYPHS[section.glyph].en}`}><Glyph k={section.glyph} size="lg" /></span>}
        </div>
      )}
      <div className="page-head">
        <div>
          <h1>{title}</h1>
          {subtitle && <p className="lead">{subtitle}</p>}
        </div>
        {actions && <div className="page-actions">{actions}</div>}
      </div>
    </header>
  );
}

/** Empty state: a large faint kanji (空, empty, unless the caller picks one) above a short line of text. */
export function EmptyState({ text = "Nothing here yet.", k = "empty", children }: { text?: string; k?: GlyphName; children?: ReactNode }) {
  return (
    <div className="empty">
      <Glyph k={k} size="xl" className="empty-glyph" />
      <p className="muted">{text}</p>
      {children}
    </div>
  );
}

/** A status chip with a small glyph prefix when the status is a known word (pending 待, accepted 承, declined 否...). */
export function StatusTag({ status, label }: { status: string; label?: string }) {
  const k = statusGlyph(status);
  return <span className="tag tag-status">{k && <Glyph k={k} size="sm" />}{label ?? status.replace(/_/g, " ")}</span>;
}

/** Ryoku-style feature row: columns split by hairline verticals, each led by a bold kanji, a heading, then dim text. */
export function GlyphColumns({ items, label }: { items: { k: GlyphName; title: ReactNode; body?: ReactNode; href?: string }[]; label?: string }) {
  return (
    <ul className="gcols" aria-label={label}>
      {items.map((it, i) => (
        <li key={i} className="gcol">
          <Glyph k={it.k} size="lg" className="gcol-glyph" />
          <h3 className="gcol-title">{it.href ? <Link href={it.href}>{it.title}</Link> : it.title}</h3>
          {it.body && <p className="gcol-body">{it.body}</p>}
        </li>
      ))}
    </ul>
  );
}

/** Loading / error / empty wrapper for API-backed sections. */
export function Async<T>({ state, empty, children }: {
  state: { data: T | undefined; error: string | null; loading: boolean; reload?: () => void };
  empty?: (d: T) => boolean;
  children: (d: T) => ReactNode;
}) {
  if (state.error) {
    // Every network surface needs a way back from an error (Kimi UI gate 6): a retry when the state can reload.
    return (
      <div role="alert" className="alert alert-error spread">
        <span>{state.error}</span>
        {state.reload && <button type="button" className="btn btn-sm" onClick={state.reload}>Try again</button>}
      </div>
    );
  }
  if (state.loading || state.data === undefined) return <p className="muted" aria-live="polite">Loading…</p>;
  if (empty?.(state.data)) return <EmptyState />;
  return <>{children(state.data)}</>;
}

export function AiLabel() {
  return <span className="tag tag-ai" title="This is an AI agent, not a person">AI</span>;
}

export function timeAgo(iso: string, now = Date.now()): string {
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}
