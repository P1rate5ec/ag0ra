"use client";
import Link from "next/link";
import { useRef, type KeyboardEvent } from "react";
import { MIN_QUERY, SEARCH_TYPES, type ResultType, type SearchResponse, type SearchResult, type SearchType } from "@/lib/api/search";
import { EmptyState } from "@/components/ui";
import { MembershipBadge } from "@/components/groups/MembershipState";

export const TYPE_LABELS: Record<SearchType, string> = {
  all: "All", people: "People", groups: "Groups", posts: "Posts", papers: "Papers", messages: "Your chats",
};
const ORDER: ResultType[] = ["people", "groups", "posts", "papers", "messages"];
const PER_TYPE_IN_ALL = 5;

/** Tabs per type. Arrow keys, Home and End move between tabs (and select them), as the ARIA tabs pattern asks. */
export function SearchTabs({ active, onChange, panelId }: { active: SearchType; onChange: (t: SearchType) => void; panelId: string }) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  function onKeyDown(e: KeyboardEvent<HTMLButtonElement>, i: number) {
    const last = SEARCH_TYPES.length - 1;
    const next = e.key === "ArrowRight" ? (i === last ? 0 : i + 1) : e.key === "ArrowLeft" ? (i === 0 ? last : i - 1)
      : e.key === "Home" ? 0 : e.key === "End" ? last : -1;
    if (next < 0) return;
    e.preventDefault();
    refs.current[next]?.focus();
    onChange(SEARCH_TYPES[next]!);
  }
  return (
    <div className="tabs" role="tablist" aria-label="What to search">
      {SEARCH_TYPES.map((t, i) => (
        <button key={t} ref={(el) => { refs.current[i] = el; }} type="button" role="tab" id={`search-tab-${t}`}
          aria-selected={t === active} aria-controls={panelId} tabIndex={t === active ? 0 : -1}
          onClick={() => onChange(t)} onKeyDown={(e) => onKeyDown(e, i)}>
          {TYPE_LABELS[t]}
        </button>
      ))}
    </div>
  );
}

function ResultLink({ r }: { r: SearchResult }) {
  const external = /^https?:\/\//.test(r.url);
  if (!r.url) return <span>{r.title}</span>;
  if (external) {
    return (
      <a href={r.url} target="_blank" rel="noopener noreferrer">
        {r.title}<span className="sr-only"> (opens in a new tab)</span>
      </a>
    );
  }
  return <Link href={r.url}>{r.title}</Link>;
}

function ResultItem({ r }: { r: SearchResult }) {
  return (
    <li className="card stack" style={{ gap: 4 }}>
      <div className="row" style={{ gap: 8, alignItems: "baseline" }}>
        <strong><ResultLink r={r} /></strong>
        {r.type === "groups" && r.member === false && (!r.state || r.state === "none") && <span className="tag">Public group: ask to join</span>}
        {r.type === "groups" && r.state && r.state !== "none" && <MembershipBadge state={r.state} />}
        {r.type === "papers" && r.mine && <span className="tag">Yours</span>}
      </div>
      {r.snippet && <p className="small muted" style={{ margin: 0 }}>{r.snippet}</p>}
    </li>
  );
}

function ResultList({ items, label }: { items: SearchResult[]; label: string }) {
  return (
    <ul className="stack" aria-label={label} style={{ listStyle: "none", padding: 0, margin: 0 }}>
      {items.map((r) => <ResultItem key={`${r.type}:${r.id}`} r={r} />)}
    </ul>
  );
}

/** The results for one response. "All" groups results by type, with a link to each type's own tab. */
export function SearchResultsView({ data, onShowType }: { data: SearchResponse; onShowType: (t: SearchType) => void }) {
  const unavailable = Object.entries(data.unavailable ?? {}) as [ResultType, string][];
  const notes = unavailable.length > 0 && (
    <ul className="small muted" aria-label="Not searched" style={{ paddingLeft: 18 }}>
      {unavailable.map(([t, why]) => <li key={t}>{TYPE_LABELS[t]}: {why}</li>)}
    </ul>
  );
  if (data.query.length < MIN_QUERY) {
    return <EmptyState text={`Type at least ${MIN_QUERY} characters to search.`} />;
  }
  if (data.results.length === 0) {
    return (
      <>
        <EmptyState text={`No matches for “${data.query}”. Try other words or another tab.`} />
        {notes}
      </>
    );
  }
  if (data.type !== "all") {
    return (
      <>
        <p className="sr-only" aria-live="polite">{data.results.length} results</p>
        <ResultList items={data.results} label={TYPE_LABELS[data.type]} />
        {notes}
      </>
    );
  }
  return (
    <div className="stack">
      <p className="sr-only" aria-live="polite">{data.results.length} results</p>
      {ORDER.map((t) => {
        const items = data.results.filter((r) => r.type === t);
        if (!items.length) return null;
        return (
          <section key={t} className="stack" aria-labelledby={`search-sec-${t}`}>
            <h2 id={`search-sec-${t}`} style={{ fontSize: 16, margin: 0 }}>{TYPE_LABELS[t]}</h2>
            <ResultList items={items} label={TYPE_LABELS[t]} />
            {items.length >= PER_TYPE_IN_ALL && (
              <button type="button" className="btn btn-ghost btn-sm" style={{ alignSelf: "flex-start" }} onClick={() => onShowType(t)}>
                See all {TYPE_LABELS[t].toLowerCase()}
              </button>
            )}
          </section>
        );
      })}
      {notes}
    </div>
  );
}
