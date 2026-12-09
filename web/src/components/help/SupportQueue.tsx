"use client";
import { useState } from "react";
import { Async, timeAgo } from "@/components/ui";
import { useApi } from "@/lib/useApi";
import { needsStaffStepUp } from "@/lib/auth/stepUp";
import { StaffStepUp } from "@/components/StaffStepUp";
import {
  CATEGORY_LABELS, PRIVACY_KIND_LABELS, STATUS_LABELS, SUPPORT_CATEGORIES, support,
  type SupportCategory, type Ticket, type TicketStatus,
} from "@/lib/api/support";
import { TicketThread } from "./TicketThread";

const STATUS_FILTERS: { value: TicketStatus | ""; label: string }[] = [
  { value: "open", label: "Waiting on staff" }, { value: "waiting", label: "Waiting on member" },
  { value: "closed", label: "Closed" }, { value: "", label: "All" },
];

/** Staff support queue: privacy requests with a deadline first, then oldest first. */
export function SupportQueue() {
  const [status, setStatus] = useState<TicketStatus | "">("open");
  const [category, setCategory] = useState<SupportCategory | "">("");
  // A staff member without a recent two-step sign-in gets 403 (N10): offer the step-up instead of an error.
  const [stepUp, setStepUp] = useState(false);
  const q = useApi(async () => {
    try {
      return await support.queue(status, category || undefined);
    } catch (e) {
      if (needsStaffStepUp(e)) { setStepUp(true); return []; }
      throw e;
    }
  }, [status, category]);
  const [open, setOpen] = useState<Ticket | null>(null);
  const [replyStatus, setReplyStatus] = useState<TicketStatus>("waiting");

  async function show(id: string) {
    setOpen(open?.id === id ? null : await support.staffGet(id));
  }
  function update(t: Ticket) {
    if (t.messages) setOpen(t);
    else if (open) setOpen({ ...open, status: t.status });
    q.setData((q.data ?? []).map((x) => (x.id === t.id ? { ...x, status: t.status } : x)));
  }

  return (
    <div className="stack">
      <div className="row">
        <div className="field">
          <label htmlFor="sq-status">Show</label>
          <select id="sq-status" value={status} onChange={(e) => setStatus(e.target.value as TicketStatus | "")} style={{ width: "auto" }}>
            {STATUS_FILTERS.map((s) => <option key={s.label} value={s.value}>{s.label}</option>)}
          </select>
        </div>
        <div className="field">
          <label htmlFor="sq-cat">Topic</label>
          <select id="sq-cat" value={category} onChange={(e) => setCategory(e.target.value as SupportCategory | "")} style={{ width: "auto" }}>
            <option value="">All topics</option>
            {SUPPORT_CATEGORIES.map((c) => <option key={c} value={c}>{CATEGORY_LABELS[c].split(" (")[0]}</option>)}
          </select>
        </div>
      </div>
      {stepUp ? <StaffStepUp /> : <Async state={q} empty={(d) => d.length === 0}>
        {(items) => items.map((t) => (
          <article key={t.id} className="card stack" aria-label={`Ticket ${t.subject}`}>
            <div className="spread">
              <div className="row">
                <span className="tag">{t.category}</span>
                {t.privacy_kind && <span className="tag tag-accent">{PRIVACY_KIND_LABELS[t.privacy_kind]}</span>}
                {t.source === "signed_out" && <span className="tag">Signed out</span>}
                <button type="button" className="btn btn-ghost btn-sm" aria-expanded={open?.id === t.id} onClick={() => void show(t.id)}>{t.subject}</button>
              </div>
              <span className="row small muted">
                <span>{STATUS_LABELS[t.status]}</span>
                {t.due_by && <span>Due {new Date(t.due_by).toLocaleDateString()}</span>}
                {t.last_activity_at && <span>{timeAgo(t.last_activity_at)}</span>}
              </span>
            </div>
            {open?.id === t.id && (
              <div className="stack">
                <p className="small muted" style={{ margin: 0 }}>
                  {open.user_id ? <>Member <code>{open.user_id}</code></> : <>Reply goes by email to {open.contact_email}</>}
                </p>
                <TicketThread ticket={open} staff onReply={async (b) => update(await support.staffReply(t.id, b, replyStatus))} />
                <div className="row">
                  <label htmlFor={`sq-after-${t.id}`} className="small">After replying, mark as</label>
                  <select id={`sq-after-${t.id}`} value={replyStatus} onChange={(e) => setReplyStatus(e.target.value as TicketStatus)} style={{ width: "auto" }}>
                    <option value="waiting">Waiting on member</option>
                    <option value="closed">Closed</option>
                    <option value="open">Still waiting on staff</option>
                  </select>
                  {open.status !== "closed" && (
                    <button type="button" className="btn btn-sm" onClick={async () => update(await support.setStatus(t.id, "closed"))}>Close without reply</button>
                  )}
                </div>
              </div>
            )}
          </article>
        ))}
      </Async>}
    </div>
  );
}
