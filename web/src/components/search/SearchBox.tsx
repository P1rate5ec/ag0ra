"use client";
import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useRouter } from "next/navigation";
import { searchHref, type SearchType } from "@/lib/api/search";

/** Window event that focuses the search box (dispatched on "/" by the keyboard shortcuts). */
export const FOCUS_SEARCH_EVENT = "agora:focus-search";

export interface SearchBoxProps {
  /** Small input for the app shell. */
  compact?: boolean;
  initialQuery?: string;
  /** Keep this tab when searching again from the results page. */
  type?: SearchType;
  autoFocus?: boolean;
}

/** One search box for Agora. Enter opens /search?q=...; listens for "agora:focus-search" to focus itself. */
export function SearchBox({ compact = false, initialQuery = "", type = "all", autoFocus = false }: SearchBoxProps) {
  const router = useRouter();
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [q, setQ] = useState(initialQuery);

  useEffect(() => {
    const focus = () => {
      input.current?.focus();
      input.current?.select();
    };
    window.addEventListener(FOCUS_SEARCH_EVENT, focus);
    return () => window.removeEventListener(FOCUS_SEARCH_EVENT, focus);
  }, []);

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!q.trim()) return;
    router.push(searchHref(q, type));
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Escape") {
      if (q) setQ("");
      else input.current?.blur();
    }
  }

  return (
    <form role="search" onSubmit={submit} className={compact ? "search-box search-box-compact row" : "search-box row"}
      aria-label="Search Agora" style={{ gap: 8, flexWrap: "nowrap", alignItems: "center" }}>
      <label htmlFor={id} className="sr-only">Search Agora</label>
      <input
        ref={input}
        id={id}
        type="search"
        name="q"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        onKeyDown={onKeyDown}
        placeholder={compact ? "Search" : "Search people, groups, posts, papers and your chats"}
        autoComplete="off"
        enterKeyHint="search"
        maxLength={200}
        autoFocus={autoFocus}
        style={{ flex: 1, minWidth: 0, ...(compact ? { padding: "6px 10px", fontSize: 14 } : {}) }}
      />
      {!compact && <button type="submit" className="btn btn-primary">Search</button>}
    </form>
  );
}
