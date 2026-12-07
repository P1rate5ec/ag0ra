"use client";
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { tickles, type Proposal, type Tickle, type TickleKind } from "@/lib/api/wave3";
import { useApi } from "@/lib/useApi";
import { AiLabel, EmptyState, StatusTag } from "@/components/ui";
import { GroupPicker } from "@/components/FeatureScreen";
import { ApiProblem } from "./NotEnabled";

const KINDS: Record<TickleKind, string> = { hypothetical: "Hypothetical", worldbuilding: "World-building", scifi_real: "Is sci-fi becoming real?" };
const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong");

export function TickleCreate({ onDone }: { onDone: () => void }) {
  const [groupId, setGroupId] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(ev: FormEvent<HTMLFormElement>) {
    ev.preventDefault();
    const f = ev.currentTarget;
    const fd = new FormData(f);
    setBusy(true); setErr(null);
    try {
      await tickles.create({
        group_id: groupId, title: String(fd.get("title") ?? "").trim(), premise: String(fd.get("premise") ?? "").trim(),
        kind: String(fd.get("kind")) as TickleKind, visibility: String(fd.get("visibility")) as "public" | "private",
      });
      f.reset(); onDone();
    } catch (e) { setErr(msg(e)); } finally { setBusy(false); }
  }
  return (
    <form className="card stack" onSubmit={submit} aria-label="New tickle">
      <h2>Start a tickle</h2>
      <GroupPicker value={groupId} onChange={setGroupId} />
      <div className="field"><label htmlFor="tk-title">Title</label><input id="tk-title" name="title" required /></div>
      <div className="field"><label htmlFor="tk-premise">Premise</label><textarea id="tk-premise" name="premise" rows={3} required /></div>
      <div className="field"><label htmlFor="tk-kind">Kind</label>
        <select id="tk-kind" name="kind" defaultValue="hypothetical">
          {Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select></div>
      <div className="field"><label htmlFor="tk-vis">Visibility</label>
        <select id="tk-vis" name="visibility" defaultValue="private"><option value="private">Private to the group</option><option value="public">Public</option></select></div>
      {err && <ApiProblem error={err} what="Tickles" />}
      <div><button className="btn btn-primary" type="submit" disabled={busy || !groupId}>{busy ? "Creating…" : "Create tickle"}</button></div>
    </form>
  );
}

export function TickleList() {
  const state = useApi(() => tickles.list(), []);
  return (
    <>
      <TickleCreate onDone={state.reload} />
      <section aria-labelledby="tk-list" style={{ marginTop: 16 }}>
        <h2 id="tk-list">Tickles</h2>
        {state.error ? <ApiProblem error={state.error} what="Tickles" />
          : state.loading || !state.data ? <p className="muted" aria-live="polite">Loading…</p>
          : state.data.items.length === 0 ? <EmptyState k="imagine" text="No tickles yet." />
          : <ul className="stack" style={{ listStyle: "none", padding: 0 }}>
            {state.data.items.map((t) => (
              <li key={t.id} className="card">
                <Link href={`/tickles/${encodeURIComponent(t.id)}`}><strong>{t.title}</strong></Link>
                <p className="muted">{t.premise}</p>
                <span className="tag">{KINDS[t.kind] ?? t.kind}</span> <span className="tag">{t.visibility}</span>
              </li>))}
          </ul>}
      </section>
    </>
  );
}

const REASONS: Record<string, string> = { outvoted: "Outvoted", expired: "Expired after 14 days" };

export function ProposalCard({ p, threshold, canVote = true, onVoted }: { p: Proposal; threshold?: number; canVote?: boolean; onVoted: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  const need = p.threshold ?? threshold;
  async function vote(v: "yes" | "no") {
    setErr(null);
    try { await tickles.vote(p.id, v); onVoted(); } catch (e) { setErr(msg(e)); }
  }
  const btn = (v: "yes" | "no") => (
    <button className={p.my_vote === v ? "btn btn-sm btn-primary" : "btn btn-sm"} type="button" aria-pressed={p.my_vote === v}
      onClick={() => void vote(v)}>{p.my_vote === v ? `You voted ${v}` : `Vote ${v}`}</button>
  );
  return (
    <li className="card">
      <p>{p.by_agent && <AiLabel />} {p.text}</p>
      <p className="muted" aria-label="Votes">
        {need ? `${p.yes} of ${need} yes votes needed` : `${p.yes} yes`} · {p.no} no
        {p.status !== "open" && <> · <StatusTag status={p.status} label={`${p.status}${p.close_reason ? `: ${REASONS[p.close_reason] ?? p.close_reason}` : ""}`} /></>}
      </p>
      {need ? <progress max={need} value={Math.min(p.yes, need)} aria-label="Progress to acceptance" /> : null}
      {p.status === "open" && p.expires_at && <p className="muted">Closes {new Date(p.expires_at).toLocaleDateString()} if not accepted.</p>}
      {p.status === "open" && canVote && (
        <div className="row">{btn("yes")}{btn("no")}</div>)}
      {err && <p role="alert" className="alert alert-error">{err}</p>}
    </li>
  );
}

export function RealityMeter({ tickle, onDone }: { tickle: Tickle; onDone: () => void }) {
  const [score, setScore] = useState(50);
  const [err, setErr] = useState<string | null>(null);
  const m = tickle.reality_meter;
  return (
    <section className="card" aria-labelledby="rm-h">
      <h2 id="rm-h">Reality meter</h2>
      <p>{m && m.median !== null && m.count > 0 ? `Median ${m.median} out of 100 from ${m.count} rating${m.count === 1 ? "" : "s"}.` : "No ratings yet."}</p>
      <label htmlFor="rm-score">How real could this be? ({score})</label>
      <input id="rm-score" type="range" min={0} max={100} value={score} onChange={(e) => setScore(Number(e.target.value))} />
      <div><button className="btn btn-sm" type="button" onClick={() => { setErr(null); tickles.reality(tickle.id, score).then(() => onDone()).catch((e) => setErr(msg(e))); }}>Submit rating</button></div>
      {err && <p role="alert" className="alert alert-error">{err}</p>}
    </section>
  );
}

export function TickleDetail({ id }: { id: string }) {
  const t = useApi(() => tickles.get(id), [id]);
  const open = useApi(() => tickles.proposals(id, "open"), [id]);
  const [text, setText] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const reload = () => { t.reload(); open.reload(); };
  if (t.error) return <ApiProblem error={t.error} what="This tickle" />;
  if (t.loading || !t.data) return <p className="muted" aria-live="polite">Loading…</p>;
  const d = t.data;
  async function propose(ev: FormEvent) {
    ev.preventDefault(); setErr(null);
    try { await tickles.propose(id, text.trim()); setText(""); reload(); } catch (e) { setErr(msg(e)); }
  }
  return (
    <div className="stack">
      <Link href="/tickles">← All tickles</Link>
      <header><h1>{d.title}</h1><p>{d.premise}</p><span className="tag">{KINDS[d.kind] ?? d.kind}</span></header>
      <section aria-labelledby="canon-h" className="card">
        <h2 id="canon-h">Canon</h2>
        {d.canon?.length ? <ol>{d.canon.map((c) => <li key={c.id}>{c.by_agent && <AiLabel />} {c.text}</li>)}</ol> : <p className="muted">Nothing accepted yet.</p>}
        <p className="muted">Entries join the canon when {d.threshold ?? "enough"} of {d.member_count ?? "the"} members vote yes.</p>
      </section>
      {d.kind === "scifi_real" && d.is_member !== false && <RealityMeter tickle={d} onDone={reload} />}
      <section aria-labelledby="open-h">
        <h2 id="open-h">Open proposals</h2>
        {open.error ? <ApiProblem error={open.error} what="Proposals" />
          : !open.data?.items.length ? <p className="muted">No open proposals.</p>
          : <ul className="stack" style={{ listStyle: "none", padding: 0 }}>{open.data.items.map((p) => <ProposalCard key={p.id} p={p} threshold={d.threshold} canVote={d.is_member !== false} onVoted={reload} />)}</ul>}
      </section>
      <form className="card stack" onSubmit={(e) => void propose(e)} aria-label="Propose an addition">
        <div className="field"><label htmlFor="pr-text">Propose an addition to the canon</label>
          <textarea id="pr-text" rows={3} value={text} onChange={(e) => setText(e.target.value)} required /></div>
        {err && <p role="alert" className="alert alert-error">{err}</p>}
        <div><button className="btn btn-primary" type="submit" disabled={!text.trim()}>Propose</button></div>
      </form>
    </div>
  );
}
