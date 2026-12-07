"use client";
import { Suspense } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { isSearchType, MIN_QUERY, search, searchHref, type SearchResponse, type SearchType } from "@/lib/api/search";
import { useApi } from "@/lib/useApi";
import { PageHeader } from "@/components/ui";
import { SearchBox } from "@/components/search/SearchBox";
import { SearchResultsView, SearchTabs } from "@/components/search/SearchResults";

/** /search?q=&type= : one search across people, groups, posts, papers and the member's own chats. */
export default function SearchPage() {
  return (
    <Suspense fallback={<p className="muted">Loading…</p>}>
      <Search />
    </Suspense>
  );
}

const PANEL_ID = "search-results";

function Search() {
  const params = useSearchParams();
  const router = useRouter();
  const q = (params.get("q") ?? "").trim();
  const raw = params.get("type");
  const type: SearchType = isSearchType(raw) ? raw : "all";
  const res = useApi<SearchResponse | null>(
    () => (q.length >= MIN_QUERY ? search.query(q, type) : Promise.resolve(null)), [q, type]);
  const go = (t: SearchType) => router.replace(searchHref(q, t));

  return (
    <div className="stack">
      <PageHeader title="Search" subtitle="People, groups, posts, papers and your own chats. You only see what you are allowed to see." />
      <SearchBox key={q} initialQuery={q} type={type} autoFocus={!q} />
      <SearchTabs active={type} onChange={go} panelId={PANEL_ID} />
      <div id={PANEL_ID} role="tabpanel" aria-labelledby={`search-tab-${type}`} tabIndex={0}>
        {!q ? (
          <p className="muted">Search for a name, a topic, a method or a paper title.</p>
        ) : q.length < MIN_QUERY ? (
          <p className="muted">Type at least {MIN_QUERY} characters to search.</p>
        ) : res.error ? (
          <div className="stack" style={{ gap: 8 }}>
            <p role="alert" className="alert alert-error">Search did not work: {res.error}</p>
            <button type="button" className="btn btn-sm" style={{ alignSelf: "flex-start" }} onClick={res.reload}>Try again</button>
          </div>
        ) : res.loading || !res.data ? (
          <p className="muted" aria-live="polite">Searching…</p>
        ) : (
          <SearchResultsView data={res.data} onShowType={go} />
        )}
      </div>
    </div>
  );
}
