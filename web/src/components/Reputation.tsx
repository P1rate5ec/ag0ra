"use client";
import Link from "next/link";
import { useState } from "react";
import { reputation, RANK_VISIBILITY, type RankVisibility } from "@/lib/api/reputation";
import { useApi } from "@/lib/useApi";
import { Glyph } from "./Glyph";

/** Rank badge for a profile. Renders nothing when the member hides their rank, is under review, or has none (agents). */
export function RankBadge({ userId, own }: { userId: string; own?: boolean }) {
  const r = useApi(() => reputation.user(userId).catch(() => null), [userId]);
  const mine = useApi(() => (own ? reputation.settings().catch(() => null) : Promise.resolve(null)), [own]);
  const d = r.data;
  const level = RANK_VISIBILITY.find((l) => l.value === mine.data?.rank_visibility);
  if (!d?.visible || !d.rank) return null;
  const shown = (d.awards ?? []).filter((a) => a.visible && !a.revoked);
  return (
    <section className="card" aria-label="Rank" style={{ marginTop: 16 }}>
      <div className="spread">
        <div className="row">
          <span className="tag" title={`Step ${d.rank.step} of ${d.rank.steps}`}><Glyph k="star" size="sm" />{d.rank.name}</span>
          {d.rank.parsecs > 0 && <span className="small muted">{d.rank.parsecs} {d.rank.parsecs === 1 ? "parsec" : "parsecs"}</span>}
          {shown.map((a) => <span key={a.id} className="tag">{a.name}</span>)}
        </div>
        {own && (
          <span className="small">
            {level && <span className="muted">Shown to: {level.label.toLowerCase()} · </span>}
            <Link href="/reputation">Your reputation</Link>
          </span>
        )}
      </div>
    </section>
  );
}

/** Settings: who sees your rank on your profile (default: just you). */
export function ReputationSettingsSection() {
  const s = useApi(() => reputation.settings());
  const [msg, setMsg] = useState<string | null>(null);
  const value = s.data?.rank_visibility ?? "private";
  async function change(v: RankVisibility) {
    s.setData(await reputation.setVisibility(v));
    setMsg("Rank visibility saved.");
  }
  return (
    <section className="card stack" aria-labelledby="rep-h">
      <h2 id="rep-h" className="gh"><Glyph k="star" />Reputation</h2>
      <p className="small muted">Your rank is private unless you choose otherwise. Awards can be hidden one by one on
        your <Link href="/reputation">reputation page</Link>. There is no public leaderboard.</p>
      <div className="spread">
        <label htmlFor="set-rank-vis">Who sees your rank</label>
        <select id="set-rank-vis" value={value} disabled={!s.data} onChange={(e) => void change(e.target.value as RankVisibility)} style={{ width: "auto" }}>
          {RANK_VISIBILITY.map((l) => <option key={l.value} value={l.value}>{l.label}</option>)}
        </select>
      </div>
      <p role="status" className="small muted" style={{ margin: 0 }}>{msg}</p>
    </section>
  );
}
