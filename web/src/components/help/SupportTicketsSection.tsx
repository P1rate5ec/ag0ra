"use client";
import Link from "next/link";
import { useState } from "react";
import { Glyph } from "@/components/Glyph";
import { ConfirmButton } from "@/components/Confirm";
import { timeAgo } from "@/components/ui";
import { useApi } from "@/lib/useApi";
import { CATEGORY_LABELS, STATUS_LABELS, support, type Ticket } from "@/lib/api/support";
import { TicketThread } from "./TicketThread";

/** Settings section: the member's own support requests, with replies. */
export function SupportTicketsSection() {
  const list = useApi(() => support.mine());
  const [open, setOpen] = useState<Ticket | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  async function show(id: string) {
    setMsg(null);
    setOpen(open?.id === id ? null : await support.get(id));
  }
  function refresh(t: Ticket) {
    setOpen(t.messages ? t : open && { ...open, status: t.status });
    list.setData((list.data ?? []).map((x) => (x.id === t.id ? { ...x, status: t.status, last_activity_at: t.last_activity_at } : x)));
  }

  return (
    <section className="card stack" aria-labelledby="support-h">
      <h2 id="support-h" className="gh"><Glyph k="help" />Support requests</h2>
      <p className="small muted">Messages you’ve sent to Agora support. Need help? Read the <Link href="/help">help centre</Link> or <Link href="/contact">contact us</Link>.</p>
      {list.error && <p role="alert" className="alert alert-error">{list.error}</p>}
      {list.loading && <p className="muted" aria-live="polite">Loading…</p>}
      {list.data && list.data.length === 0 && <p className="small">You haven’t contacted support.</p>}
      {list.data && list.data.length > 0 && (
        <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {list.data.map((t) => (
            <li key={t.id} className="stack">
              <div className="spread">
                <button type="button" className="btn btn-ghost btn-sm" aria-expanded={open?.id === t.id} onClick={() => void show(t.id)}>
                  {t.subject}
                </button>
                <span className="row small">
                  <span className={`tag${t.status === "waiting" ? " tag-new" : ""}`}>{STATUS_LABELS[t.status]}</span>
                  <span className="muted">{CATEGORY_LABELS[t.category]?.split(" (")[0]}</span>
                  {t.last_activity_at && <span className="muted">{timeAgo(t.last_activity_at)}</span>}
                </span>
              </div>
              {open?.id === t.id && (
                <div className="stack" style={{ paddingLeft: "var(--space-3)" }}>
                  <TicketThread ticket={open} onReply={async (b) => refresh(await support.reply(t.id, b))} />
                  {open.status !== "closed" && (
                    <div className="row">
                      <ConfirmButton label="Close request" question="Close this request? A reply opens it again." yesLabel="Close" danger={false}
                        onConfirm={async () => { refresh(await support.close(t.id)); setMsg("Request closed."); }} />
                    </div>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      <p role="status" className="small muted" style={{ margin: 0 }}>{msg}</p>
    </section>
  );
}
