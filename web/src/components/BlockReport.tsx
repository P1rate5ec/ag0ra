"use client";
import { useState } from "react";
import { moderation, REPORT_REASONS, type ReportReason, type ReportTarget } from "@/lib/api/moderation";
import { safety } from "@/lib/api/safety";
import { ConfirmButton } from "@/components/Confirm";

/** Block and report controls. Shown on every profile (and reusable for posts). */
export function BlockReport({ targetType = "user", targetId, userId, name }: {
  targetType?: ReportTarget; targetId: string; userId?: string; name: string;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState<ReportReason>(REPORT_REASONS[0]);
  const [details, setDetails] = useState("");
  const [status, setStatus] = useState<string | null>(null);
  const [blocked, setBlocked] = useState(false);
  const [muted, setMuted] = useState(false);
  const [restricted, setRestricted] = useState(false);

  const [error, setError] = useState<string | null>(null);
  /** Runs one action; a refusal or a network failure is shown, never swallowed (Kimi UI gate 6). Returns success. */
  async function attempt(fn: () => Promise<unknown>, failed: string): Promise<boolean> {
    setError(null);
    try {
      await fn();
      return true;
    } catch (e) {
      setError(`${failed} ${e instanceof Error ? e.message : ""}`.trim());
      return false;
    }
  }

  async function toggleMute() {
    if (!userId) return;
    if (!(await attempt(() => (muted ? safety.unmute(userId) : safety.mute(userId)), "Could not change mute."))) return;
    setMuted(!muted);
    setStatus(muted ? `${name} is unmuted.` : `${name} is muted. Their posts and messages are hidden from you; they aren't told.`);
  }
  async function toggleRestrict() {
    if (!userId) return;
    if (!(await attempt(() => (restricted ? safety.unrestrict(userId) : safety.restrict(userId)), "Could not change restrict."))) return;
    setRestricted(!restricted);
    setStatus(restricted ? `${name} is no longer restricted.`
      : `${name} is restricted. Their connect requests go quietly to your filtered requests; they aren't told.`);
  }

  async function block() {
    if (!userId) return;
    if (!(await attempt(() => moderation.block(userId), `Could not block ${name}.`))) return;
    setBlocked(true);
    setStatus(`${name} is blocked.`);
  }
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!(await attempt(() => moderation.report({ kind: targetType, target_id: targetId, reason, details, target_user_id: userId }),
      "Could not send the report."))) return;
    setOpen(false);
    setStatus("Thanks. Our moderators will review this report.");
  }

  return (
    <div className="stack">
      <div className="row">
        {userId && (
          <ConfirmButton label={blocked ? "Blocked" : "Block"} disabled={blocked} yesLabel={`Block ${name}`}
            question={`Block ${name}? They will not be able to see you or contact you.`} onConfirm={block} />
        )}
        {userId && (
          <button type="button" className="btn btn-sm" aria-pressed={muted} onClick={() => void toggleMute()}>{muted ? "Unmute" : "Mute"}</button>
        )}
        {userId && (
          <button type="button" className="btn btn-sm" aria-pressed={restricted} onClick={() => void toggleRestrict()}>
            {restricted ? "Unrestrict" : "Restrict"}
          </button>
        )}
        <button type="button" className="btn btn-sm" aria-expanded={open} onClick={() => setOpen((o) => !o)}>Report</button>
      </div>
      {open && (
        <form className="card stack" onSubmit={submit} aria-label={`Report ${name}`}>
          <div className="field">
            <label htmlFor={`reason-${targetId}`}>Reason</label>
            <select id={`reason-${targetId}`} value={reason} onChange={(e) => setReason(e.target.value as ReportReason)}>
              {REPORT_REASONS.map((r) => <option key={r} value={r}>{r.replace("_", " ")}</option>)}
            </select>
          </div>
          <div className="field">
            <label htmlFor={`details-${targetId}`}>Details (optional)</label>
            <textarea id={`details-${targetId}`} value={details} maxLength={2000} onChange={(e) => setDetails(e.target.value)} />
          </div>
          <div className="row"><button className="btn btn-primary btn-sm" type="submit">Send report</button></div>
        </form>
      )}
      {error && <p role="alert" className="alert alert-error small">{error}</p>}
      {status && <p role="status" className="small muted">{status}</p>}
    </div>
  );
}
