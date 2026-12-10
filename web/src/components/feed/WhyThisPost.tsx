"use client";
import Link from "next/link";
import { useState } from "react";
import { feed } from "@/lib/api/feed";
import type { Why } from "@/lib/api/feed";
import { useT } from "@/lib/i18n";

/** The one-line answer to "why am I seeing this?", worded from the server's codes. */
export function useWhyLead(why: Why | undefined, name: string): string | null {
  const t = useT();
  return why ? t(`fy.lead.${why.lead}`, { name }) : null;
}

/** "Why this post?" on a For you card: the reasons (strongest first), what lowered the post, and the two private
 * feedback buttons. Everything shown is the member's own data or something they can already see. */
export function WhyThisPost({ statusId, why, name, feedback, onFeedback }: {
  statusId: string;
  why: Why;
  /** The author's display name. */
  name: string;
  feedback: "less" | "more" | null;
  onFeedback: (kind: "less" | "more" | null) => void;
}) {
  const t = useT();
  const lead = useWhyLead(why, name);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function send(kind: "less" | "more" | null) {
    if (busy) return;
    setBusy(true);
    setErr(null);
    try {
      await feed.feedback(statusId, kind);
      onFeedback(kind);
    } catch (e) {
      setErr(`${t("fy.failed")} ${e instanceof Error ? e.message : ""}`.trim());
    } finally {
      setBusy(false);
    }
  }

  return (
    <details className="fy-why">
      <summary><span className="lbl">{t("fy.why")}</span> <span className="small">{lead}</span></summary>
      <div className="fy-why-body stack">
        {why.reasons.length > 0 && (
          <ul className="fy-why-list" aria-label={t("fy.reasons")}>
            {why.reasons.map((r) => (
              <li key={r.code}>
                <span>{r.code === "field" ? t("fy.reason.field", { fields: (r.fields ?? []).join(", ") })
                  : r.code === "tie" ? t(`fy.reason.tie.${r.tie ?? "group"}`) : t(`fy.reason.${r.code}`)}</span>
                <span className="lbl">{t("fy.share", { pct: Math.round(r.share * 100) })}</span>
              </li>
            ))}
          </ul>
        )}
        {why.adjustments.length > 0 && (
          <ul className="fy-why-list small muted" aria-label={t("fy.adjustments")}>
            {why.adjustments.map((a) => <li key={a.code}><span>{t(`fy.adj.${a.code}`)}</span></li>)}
          </ul>
        )}
        <div className="row" role="group" aria-label={t("fy.feedback")}>
          <button type="button" className="btn btn-sm" aria-pressed={feedback === "more"} disabled={busy}
            onClick={() => send(feedback === "more" ? null : "more")}>{t("fy.more")}</button>
          <button type="button" className="btn btn-sm" disabled={busy} onClick={() => send("less")}>{t("fy.less")}</button>
        </div>
        <p className="small muted" style={{ margin: 0 }}>
          {feedback === "more" ? `${t("fy.moreDone")} ` : ""}{t("fy.private")}{" "}
          <Link href="/settings#feed">{t("fy.how")}</Link>
        </p>
        {err && <p role="alert" className="alert alert-error small">{err}</p>}
      </div>
    </details>
  );
}

/** What replaces a card after "Show less like this": a short note with Undo. */
export function LessNote({ statusId, onUndo }: { statusId: string; onUndo: () => void }) {
  const t = useT();
  const [err, setErr] = useState<string | null>(null);
  async function undo() {
    setErr(null);
    try {
      await feed.feedback(statusId, null);
      onUndo();
    } catch (e) {
      setErr(`${t("fy.failed")} ${e instanceof Error ? e.message : ""}`.trim());
    }
  }
  return (
    <div className="card post fy-less" role="status">
      <p className="small" style={{ margin: 0 }}>{t("fy.lessDone")}{" "}
        <button type="button" className="btn btn-sm btn-ghost" onClick={undo}>{t("fy.undo")}</button></p>
      {err && <p role="alert" className="alert alert-error small">{err}</p>}
    </div>
  );
}
