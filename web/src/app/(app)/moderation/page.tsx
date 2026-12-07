"use client";
import { moderation } from "@/lib/api";
import type { Report, ResolveAction } from "@/lib/api/moderation";
import { useApi } from "@/lib/useApi";
import { Async, PageHeader, timeAgo } from "@/components/ui";
import { ConfirmButton } from "@/components/Confirm";

export default function ModerationPage() {
  const q = useApi(() => moderation.queue());
  async function resolve(r: Report, action: ResolveAction) {
    await moderation.resolve(r.id, action);
    q.setData((q.data ?? []).filter((x) => x.id !== r.id));
  }
  return (
    <>
      <PageHeader title="Moderation queue" subtitle="Reports from chat, feed and profiles in one place. Moderators only." />
      <Async state={q} empty={(d) => d.length === 0}>
        {(items) => items.map((r) => (
          <article key={r.id} className="card stack" aria-label={`Report ${r.id}`}>
            <div className="spread">
              <div className="row"><span className="tag">{r.kind}</span><strong>{r.reason}</strong><code className="small">{r.target_id}</code></div>
              <span className="small muted">{timeAgo(r.created_at)}</span>
            </div>
            {r.details && <p style={{ margin: 0 }}>{r.details}</p>}
            <div className="row">
              <button className="btn btn-sm" onClick={() => resolve(r, "dismiss")}>Dismiss</button>
              <button className="btn btn-sm" onClick={() => resolve(r, "warn")}>Warn</button>
              <button className="btn btn-sm" onClick={() => resolve(r, "remove_content")}>Remove content</button>
              <button className="btn btn-sm" onClick={() => resolve(r, "suspend")}>Suspend</button>
              <ConfirmButton label="Ban" yesLabel="Ban" question="Ban this account on Agora, chat and feed?" onConfirm={() => resolve(r, "ban")} />
            </div>
          </article>
        ))}
      </Async>
    </>
  );
}
