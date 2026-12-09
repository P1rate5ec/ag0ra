"use client";
import { useState } from "react";
import { moderation } from "@/lib/api";
import { ApiError } from "@/lib/api/http";
import type { Report, ResolveAction } from "@/lib/api/moderation";
import { useApi } from "@/lib/useApi";
import { needsStaffStepUp } from "@/lib/auth/stepUp";
import { StaffStepUp } from "@/components/StaffStepUp";
import { Async, PageHeader, timeAgo } from "@/components/ui";
import { ConfirmButton } from "@/components/Confirm";

/** Kinds whose author the server cannot bind from the report itself (third-pass N11): a moderator names them. */
const UNBOUND_KINDS = new Set(["chat_message", "group", "other"]);
const STEP_UP = "step_up" as const;

export default function ModerationPage() {
  const q = useApi(async () => {
    try {
      return await moderation.queue();
    } catch (e) {
      if (needsStaffStepUp(e)) return STEP_UP;
      throw e;
    }
  });
  if (q.data === STEP_UP) {
    return (
      <>
        <PageHeader title="Moderation queue" subtitle="Reports from chat, feed and profiles in one place. Moderators only." />
        <StaffStepUp />
      </>
    );
  }
  const items = q.data;
  return (
    <>
      <PageHeader title="Moderation queue" subtitle="Reports from chat, feed and profiles in one place. Moderators only." />
      <Async state={{ ...q, data: items }} empty={(d) => d.length === 0}>
        {(list) => list.map((r) => (
          <ReportCard key={r.id} report={r} onDone={(updated) => q.setData(
            updated && updated.status === "awaiting_second"
              ? list.map((x) => (x.id === r.id ? { ...x, ...updated } : x))
              : list.filter((x) => x.id !== r.id))} />
        ))}
      </Async>
    </>
  );
}

function ReportCard({ report: r, onDone }: { report: Report; onDone: (updated: Report | null) => void }) {
  const needsAuthor = UNBOUND_KINDS.has(r.kind) && !r.target_user_id;
  const [author, setAuthor] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [stepUp, setStepUp] = useState(false);

  async function resolve(action: ResolveAction) {
    setError(null);
    const target = action !== "dismiss" && needsAuthor ? author.trim() : "";
    if (action !== "dismiss" && needsAuthor && !target) {
      setError("Name the author first: paste the member id of the person who wrote the reported message.");
      return;
    }
    try {
      onDone(await moderation.resolve(r.id, action, "", target || undefined));
    } catch (e) {
      if (needsStaffStepUp(e)) setStepUp(true);
      else setError(e instanceof ApiError ? e.message : "Could not resolve this report. Try again.");
    }
  }

  return (
    <article className="card stack" aria-label={`Report ${r.id}`}>
      <div className="spread">
        <div className="row"><span className="tag">{r.kind}</span><strong>{r.reason}</strong><code className="small">{r.target_id}</code></div>
        <span className="small muted">{timeAgo(r.created_at)}</span>
      </div>
      {r.details && <p style={{ margin: 0 }}>{r.details}</p>}
      {r.status === "awaiting_second" && (
        <p className="small" role="status" style={{ margin: 0 }}>
          {r.proposed_action === "ban" ? "Ban" : "Suspension"} proposed{r.proposed_by ? ` by ${r.proposed_by}` : ""}: another
          moderator (or an admin) must confirm it.
        </p>
      )}
      {needsAuthor && (
        <label className="stack small">
          <span>Author of the reported {r.kind === "chat_message" ? "message" : "content"} (member id). Needed for every
            action except dismiss: check the message in chat first.</span>
          <input className="input" value={author} onChange={(e) => setAuthor(e.target.value)} placeholder="member id"
            aria-label="Author of the reported content" />
          {r.claimed_user_id && (
            <span className="muted">The reporter named {r.claimed_user_id} (not verified; never acted on by itself).</span>
          )}
        </label>
      )}
      {stepUp && <StaffStepUp />}
      {error && <p role="alert" className="alert alert-error" style={{ margin: 0 }}>{error}</p>}
      <div className="row">
        <button className="btn btn-sm" onClick={() => resolve("dismiss")}>Dismiss</button>
        <button className="btn btn-sm" onClick={() => resolve("warn")}>Warn</button>
        <button className="btn btn-sm" onClick={() => resolve("remove_content")}>Remove content</button>
        <button className="btn btn-sm" onClick={() => resolve("suspend")}>
          {r.status === "awaiting_second" && r.proposed_action === "suspend" ? "Confirm suspension" : "Suspend"}</button>
        <ConfirmButton label={r.status === "awaiting_second" && r.proposed_action === "ban" ? "Confirm ban" : "Ban"}
          yesLabel="Ban" question="Ban this account on Agora, chat and feed?" onConfirm={() => resolve("ban")} />
      </div>
    </article>
  );
}
