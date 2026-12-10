"use client";
import { useState, type FormEvent } from "react";
import { moderation, REPORT_REASONS, type ReportReason } from "@/lib/api/moderation";
import { useT } from "@/lib/i18n";

/** Report someone else's post to the moderators (moderation report of kind feed_status; the server reads the author
 * from the feed engine, so the client never names who wrote it). The author is not told. */
export function ReportPostForm({ statusId, onDone }: { statusId: string; onDone: (msg: string) => void }) {
  const t = useT();
  const [reason, setReason] = useState<ReportReason>(REPORT_REASONS[0]);
  const [details, setDetails] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await moderation.report({ kind: "feed_status", target_id: statusId, reason, details: details.trim() || undefined });
      onDone(t("post.reported"));
    } catch (ex) {
      setErr(`${t("post.failed.report")} ${ex instanceof Error ? ex.message : ""}`.trim());
    } finally {
      setBusy(false);
    }
  }
  const id = `rp-${statusId}`;
  return (
    <form className="card stack" onSubmit={submit} aria-label={t("post.reportHeading")}>
      <div className="field">
        <label htmlFor={`${id}-reason`}>{t("post.reportReason")}</label>
        <select id={`${id}-reason`} value={reason} onChange={(e) => setReason(e.target.value as ReportReason)}>
          {REPORT_REASONS.map((r) => <option key={r} value={r}>{r.replace("_", " ")}</option>)}
        </select>
      </div>
      <div className="field">
        <label htmlFor={`${id}-details`}>{t("post.reportDetails")}</label>
        <textarea id={`${id}-details`} maxLength={2000} value={details} onChange={(e) => setDetails(e.target.value)} />
      </div>
      <div className="row">
        <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>{t("post.reportSend")}</button>
      </div>
      {err && <p role="alert" className="alert alert-error small">{err}</p>}
    </form>
  );
}
