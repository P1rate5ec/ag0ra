"use client";
import Link from "next/link";
import { tools, toItems } from "@/lib/api/tools";
import { useApi } from "@/lib/useApi";
import { Glyph } from "@/components/Glyph";

/** Accepted, visible assists shown on a profile (GET /assists/user/{id}). Renders nothing when there are none. */
export function ProfileAssists({ userId }: { userId: string }) {
  const s = useApi(() => tools.get(`/assists/user/${encodeURIComponent(userId)}`).then(toItems).catch(() => []), [userId]);
  if (!s.data?.length) return null;
  return (
    <section className="card" aria-label="Assists" style={{ marginTop: 16 }}>
      <h2 className="gh"><Glyph k="aid" />Assists</h2>
      <ul className="stack" style={{ margin: 0, paddingLeft: 18 }}>
        {s.data.map((a, i) => <li key={String(a.id ?? i)}>{String(a.text ?? "")}</li>)}
      </ul>
    </section>
  );
}

type Bridge = { key?: string; problem?: string; explanation?: string; their_term?: string; paper?: { title?: string; field?: string; year?: number } };

/** One report item as text (services rosetta: problem, explanation, paper{title, field}). */
export function bridgeText(it: Bridge): { head: string; detail: string } {
  const paper = it.paper ?? {};
  const where = [paper.field, paper.title ? `"${paper.title}"` : ""].filter(Boolean).join(": ");
  return { head: [it.problem, where].filter(Boolean).join(" → "), detail: it.explanation ?? "" };
}

/** Rosetta Blind Spot Report teaser for Home and onboarding (GET /rosetta/report). Members who have not turned on AI
 * features get a short note instead (the server generates nothing for them). Hidden on error or when empty. */
export function BlindSpotCard() {
  const s = useApi(() => tools.get("/rosetta/report").catch(() => null), []);
  const data = (s.data ?? null) as { needs_ai_opt_in?: boolean } | null;
  if (data?.needs_ai_opt_in) {
    return (
      <section className="card" aria-label="Blind Spot Report" style={{ marginBottom: 16 }}>
        <h2>Your blind spots <span className="tag tag-ai">AI</span></h2>
        <p className="small muted">Ideas from other fields that already solve problems like yours. This reads your profile with AI, so it is off until you allow AI features.</p>
        <Link href="/settings#ai-h" className="btn btn-sm">Turn on AI features</Link>
      </section>
    );
  }
  const items = (toItems(data) as Bridge[]).map((it) => ({ key: it.key, ...bridgeText(it) })).filter((it) => it.head).slice(0, 3);
  if (!items.length) return null;
  return (
    <section className="card" aria-label="Blind Spot Report" style={{ marginBottom: 16 }}>
      <div className="spread">
        <h2 className="gh"><Glyph k="gap" />Your blind spots <span className="tag tag-ai">AI</span></h2>
        <Link href="/rosetta" className="small">Full report</Link>
      </div>
      <ul className="stack" style={{ margin: 0, paddingLeft: 18 }}>
        {items.map((it, i) => (
          <li key={String(it.key ?? i)}>{it.head}{it.detail && <><br /><span className="small muted">{it.detail}</span></>}</li>
        ))}
      </ul>
    </section>
  );
}
