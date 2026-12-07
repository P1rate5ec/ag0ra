"use client";
import { useState } from "react";
import { reputation, sourceLabel, type Award, type MyReputation } from "@/lib/api/reputation";
import { useApi } from "@/lib/useApi";
import { Async, EmptyState, PageHeader, StatusTag, timeAgo } from "@/components/ui";
import { Glyph } from "@/components/Glyph";
import { ReputationSettingsSection } from "@/components/Reputation";

export default function ReputationPage() {
  const me = useApi(() => reputation.me());
  return (
    <>
      <PageHeader title="Your reputation"
        subtitle="Radiants come from help someone else confirmed. Nothing here is for sale, and there are no streaks." />
      <Async state={me}>{(d) => <Body d={d} onAward={(a) => me.setData({ ...d, awards: d.awards.map((x) => (x.id === a.id ? a : x)) })} />}</Async>
    </>
  );
}

function Body({ d, onAward }: { d: MyReputation; onAward: (a: Award) => void }) {
  const r = d.rank;
  const pct = Math.round(r.progress * 100);
  return (
    <div className="stack">
      <section className="card stack" aria-labelledby="rank-h">
        <h2 id="rank-h" className="gh"><Glyph k="star" />{r.name}</h2>
        <p className="small muted" style={{ margin: 0 }}>
          Step {r.step} of {r.steps} · {r.radiants.toLocaleString()} Radiants{r.parsecs > 0 ? ` · ${r.parsecs} ${r.parsecs === 1 ? "parsec" : "parsecs"}` : ""}
          {d.chronons > 0 ? ` · active in ${d.chronons} ${d.chronons === 1 ? "month" : "months"}` : ""}
        </p>
        {r.next_at !== null ? (
          <>
            <progress value={pct} max={100} aria-label={`Progress to ${r.next_name}`} style={{ width: "100%" }} />
            <p className="small" style={{ margin: 0 }}>{(r.next_at - r.radiants).toLocaleString()} Radiants to {r.next_name}</p>
          </>
        ) : <p className="small" style={{ margin: 0 }}>The top of the ladder. Finn salutes you.</p>}
        {d.vectors.length > 0 && (
          <p className="small muted" style={{ margin: 0 }}>
            Fields you helped: {d.vectors.map((v) => `${v.field} ${Math.round(v.share * 100)}%`).join(", ")}
          </p>
        )}
        {d.settings.under_review && <StatusTag status="under_review" label="Under review: hidden from others for now" />}
        {d.proposal && <p className="small muted" style={{ margin: 0 }}>The ladder numbers are still a proposal and may change.</p>}
      </section>

      <section className="card stack" aria-labelledby="recent-h">
        <h2 id="recent-h" className="gh"><Glyph k="ledger" />Recent Radiants</h2>
        {d.recent.length === 0 ? <EmptyState text="No Radiants yet. Help someone and have it accepted." /> : (
          <ul className="stack plain">
            {d.recent.map((c) => (
              <li key={c.id} className="spread">
                <span>
                  {sourceLabel(c.source_event)}
                  {c.reversal && <> <StatusTag status="reversed" /></>}
                  {!c.reversal && c.amount < c.requested && <span className="small muted"> (limit reached: {c.requested - c.amount} not counted)</span>}
                </span>
                <span className="row">
                  <strong>{c.amount > 0 ? `+${c.amount}` : c.amount}</strong>
                  <span className="small muted">{timeAgo(c.created_at)}</span>
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="card stack" aria-labelledby="awards-h">
        <h2 id="awards-h" className="gh"><Glyph k="seal" />Awards</h2>
        <p className="small muted" style={{ margin: 0 }}>You have {d.peer_awards_left} of 3 peer awards left to give this week.</p>
        {d.awards.length === 0 ? <EmptyState text="No awards yet." /> : (
          <ul className="stack plain">{d.awards.map((a) => <AwardRow key={a.id} a={a} onChange={onAward} />)}</ul>
        )}
      </section>

      <ReputationSettingsSection />
    </div>
  );
}

function AwardRow({ a, onChange }: { a: Award; onChange: (a: Award) => void }) {
  const [busy, setBusy] = useState(false);
  async function toggle() {
    setBusy(true);
    try {
      onChange(await reputation.setAwardVisible(a.id, !a.visible));
    } finally {
      setBusy(false);
    }
  }
  return (
    <li className="spread">
      <span className="row">
        <span className="tag">{a.name}</span>
        {a.note && <span className="small">{a.note}</span>}
        <span className="small muted">{timeAgo(a.created_at)}</span>
      </span>
      <button className="btn btn-sm btn-ghost" disabled={busy} onClick={() => void toggle()}>
        {a.visible ? "Hide from profile" : "Show on profile"}<span className="sr-only">: {a.name}</span>
      </button>
    </li>
  );
}
