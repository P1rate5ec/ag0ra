"use client";
import Link from "next/link";
import { useState } from "react";
import { matching, requests } from "@/lib/api";
import type { Suggestion } from "@/lib/api/matching";
import { useQuery } from "@/lib/useApi";
import { invalidate } from "@/lib/queryCache";
import { Async, PageHeader } from "@/components/ui";
import { SuggestionCard } from "@/components/SuggestionCard";
import { Glyph } from "@/components/Glyph";

export default function DiscoverPage() {
  const list = useQuery(["matching", "suggestions"], () => matching.suggestions());
  const collision = useQuery(["matching", "collision"], () => matching.collision());
  const saved = useQuery(["matching", "saved"], () => matching.saved());
  const [status, setStatus] = useState<string | null>(null);

  const remove = (s: Suggestion) => list.setData((list.data ?? []).filter((x) => x.user_id !== s.user_id));
  async function act(s: Suggestion, kind: "save" | "skip") {
    try {
      await (kind === "save" ? matching.save(s.user_id) : matching.skip(s.user_id));
    } catch (e) {
      setStatus(e instanceof Error ? e.message : "Could not update the suggestion. Try again.");
      return;
    }
    remove(s);
    if (kind === "save") invalidate(["matching", "saved"]);
    setStatus(kind === "save" ? `Saved ${s.display_name}.` : `Skipped ${s.display_name}.`);
  }
  async function toggleCollision(on: boolean) {
    try {
      await matching.collisionOptIn(on);
    } catch (e) {
      setStatus(e instanceof Error ? e.message : "Could not change your weekly intros. Try again.");
      return;
    }
    collision.reload();
  }
  async function connect(s: Suggestion, note: string) {
    try {
      await requests.send(s.user_id, note);
      remove(s);
      invalidate(["requests"]);
      setStatus(`Request sent to ${s.display_name}.`);
    } catch (e) {
      setStatus(e instanceof Error ? e.message : "Could not send request");
    }
  }

  return (
    <>
      <PageHeader title="Discover" subtitle="People whose work fits yours, including in other fields." />
      <Async state={collision}>
        {(st) => st.collision ? ((c) => (
          <section className="card stack" aria-labelledby="cotw" style={{ borderColor: "var(--accent)" }}>
            <span className="tag tag-accent" style={{ alignSelf: "flex-start" }}>Collision of the Week · {c.week}</span>
            <h2 id="cotw" style={{ margin: 0 }}><Link href={`/profile/${encodeURIComponent(c.user_id)}`}>{c.display_name}</Link></h2>
            <p className="why">{c.bridge}</p>
            <div className="row"><button type="button" className="btn btn-sm btn-ghost" onClick={() => toggleCollision(false)}>Stop weekly intros</button></div>
          </section>
        ))(st.collision) : (
          <section className="card spread">
            <span><strong>Collision of the Week</strong><br /><span className="small muted">One opt-in weekly intro to someone in a distant field whose work overlaps yours.</span></span>
            {!st.opted_in && <button type="button" className="btn btn-sm" onClick={() => toggleCollision(true)}>Opt in</button>}
          </section>
        )}
      </Async>
      <p role="status" aria-live="polite" className="small muted">{status}</p>
      <h2 className="gh section-h"><Glyph k="seek" />Suggestions</h2>
      <Async state={list} empty={(d) => d.length === 0}>
        {(items) => (
          <div className="grid">
            {items.map((s) => (
              <SuggestionCard key={s.user_id} s={s} onSave={(x) => act(x, "save")} onSkip={(x) => act(x, "skip")} onConnect={connect} />
            ))}
          </div>
        )}
      </Async>
      <section className="card" aria-labelledby="saved-h" style={{ marginTop: 16 }}>
        <h2 id="saved-h">Saved for later</h2>
        <Async state={saved} empty={(d) => d.length === 0}>
          {(items) => (
            <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
              {items.map((s) => (
                <li key={s.user_id}>
                  <Link href={`/profile/${encodeURIComponent(s.user_id)}`}>{s.display_name}</Link>
                  {s.headline && <span className="small muted"> · {s.headline}</span>}
                  {s.why && <><br /><span className="small muted">{s.why}</span></>}
                </li>
              ))}
            </ul>
          )}
        </Async>
      </section>
    </>
  );
}
