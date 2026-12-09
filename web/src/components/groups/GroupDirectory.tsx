"use client";
// The public group directory (plan Phase 2 item 6). Only groups their admins made public are listed; private groups
// are reached through an invite. Asking to join sends a request that an admin approves.
import { useEffect, useState } from "react";
import { groups, type ExploreResult } from "@/lib/api/groups";
import { useApi } from "@/lib/useApi";
import { EmptyState } from "@/components/ui";
import { GroupPreviewCard } from "./JoinPreview";

export const DEBOUNCE_MS = 150;

export function GroupDirectory({ initialQuery = "" }: { initialQuery?: string }) {
  const [text, setText] = useState(initialQuery);
  const [q, setQ] = useState(initialQuery.trim());
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  useEffect(() => {
    const t = setTimeout(() => setQ(text.trim()), DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [text]);
  const res = useApi<ExploreResult>(() => groups.explore(q), [q]);

  async function ask(id: string) {
    setBusy(true);
    setMsg(null);
    try {
      await groups.requestJoin(id, "");
      setMsg({ ok: true, text: "Request sent. A group admin will answer." });
      res.reload();
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : "Could not send the request" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      <form role="search" onSubmit={(e) => { e.preventDefault(); setQ(text.trim()); }}>
        <label htmlFor="explore-q">Search public groups</label>
        <input id="explore-q" type="search" value={text} onChange={(e) => setText(e.target.value)}
          placeholder="A topic, a method or a group name" autoComplete="off" />
      </form>
      <p className="small muted flush">
        Only groups whose admins chose to list them appear here. Private groups never do: you join those with an invite.
      </p>
      {msg && <p role={msg.ok ? "status" : "alert"} className={msg.ok ? "small" : "small alert-error"}>{msg.text}</p>}
      {res.error ? (
        <div className="stack" style={{ gap: 8 }}>
          <p role="alert" className="alert alert-error">Could not load groups: {res.error}</p>
          <button type="button" className="btn btn-sm" style={{ alignSelf: "flex-start" }} onClick={res.reload}>Try again</button>
        </div>
      ) : res.loading || !res.data ? (
        <p className="muted" aria-live="polite">Loading groups…</p>
      ) : res.data.groups.length === 0 ? (
        <EmptyState text={q ? `No public group matches “${q}”.` : "No public groups yet. Start one from Chats & groups and make it public."} />
      ) : (
        <>
          <p className="sr-only" aria-live="polite">{res.data.total} groups</p>
          <ul className="stack" aria-label="Public groups" style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {res.data.groups.map((g) => <li key={g.id}><GroupPreviewCard card={g} onAsk={ask} busy={busy} /></li>)}
          </ul>
        </>
      )}
    </div>
  );
}
