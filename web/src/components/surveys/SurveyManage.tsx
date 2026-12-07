"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { QUESTION_LABELS, money, surveys, type OwnedSurvey, type PublishResult } from "@/lib/api/surveys";
import { useApi } from "@/lib/useApi";
import { Async, StatusTag } from "@/components/ui";
import { ResultsView } from "./ResultsView";
import { paymentLabel } from "./SurveyLists";
import { ConfirmButton } from "@/components/Confirm";

function downloadText(name: string, text: string, type: string) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

/** Owner view: status, payment and review state, reach bucket, publish / close / delete / export, results. */
export function SurveyManage({ survey, onChange }: { survey: OwnedSurvey; onChange: (s: OwnedSurvey) => void }) {
  const router = useRouter();
  const s = survey;
  const reach = useApi(() => (s.audience === "agora" ? surveys.reach(s.id) : Promise.resolve(null)), [s.id, s.audience]);
  const results = useApi(() => (s.status === "draft" ? Promise.resolve(null) : surveys.results(s.id)), [s.id, s.status]);
  const [publishOut, setPublishOut] = useState<PublishResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function act(fn: () => Promise<void>) {
    setBusy(true);
    setErr(null);
    try { await fn(); } catch (x) {
      // 402 carries the checkout in the error detail.
      const d = (x as { detail?: unknown }).detail as PublishResult | undefined;
      if (d && typeof d === "object" && d.status === "payment_required") setPublishOut(d);
      else setErr(x instanceof Error ? x.message : "Something went wrong");
    } finally { setBusy(false); }
  }
  const publish = () => act(async () => {
    const out = await surveys.publish(s.id);
    setPublishOut(out);
    if (out.status !== "payment_required") onChange(await surveys.get(s.id));
  });
  const close = () => act(async () => onChange(await surveys.close(s.id)));
  const remove = () => act(async () => {
    await surveys.remove(s.id);
    router.push("/surveys");
  });
  const exportJson = () => act(async () => downloadText(`survey-${s.id}.json`, JSON.stringify(await surveys.exportJson(s.id), null, 2), "application/json"));

  return (
    <div className="stack">
      <section className="card stack" aria-label="Survey status">
        <div className="spread"><h2>{s.title || "Untitled draft"}</h2><StatusTag status={s.status} /></div>
        <dl className="kv">
          <div><dt>Audience</dt><dd>{s.audience === "group" ? "Anonymous poll in a group" : s.sponsored ? `Agora-wide, sponsored by ${s.sponsor_name}` : "Agora-wide"}</dd></div>
          <div><dt>Payment</dt><dd>{paymentLabel(s)}</dd></div>
          {s.sponsored && <div><dt>Review</dt><dd>{s.review_status ? <StatusTag status={s.review_status} /> : "Not submitted"}{s.review_reason ? ` · ${s.review_reason.replace(/_/g, " ")}` : ""}{s.review_note ? `: ${s.review_note}` : ""}</dd></div>}
          {reach.data && <div><dt>Likely reach</dt><dd>{reach.data.reach} opted-in members</dd></div>}
          <div><dt>Results shown after</dt><dd>{s.min_k} answers</dd></div>
          {s.closes_at && <div><dt>{s.status === "closed" ? "Closed" : "Closes"}</dt><dd>{new Date(s.closes_at).toLocaleString()}</dd></div>}
          {s.audience === "agora" && <div><dt>Data kept</dt><dd>{s.retention_days} days after closing{s.raw_export ? " · anonymous rows downloadable" : ""}</dd></div>}
          <div><dt>Reactions</dt><dd>{s.likes} likes · {s.dislikes} dislikes</dd></div>
        </dl>
        {publishOut?.status === "payment_required" && (
          <div className="alert" role="status">
            <p>Posting costs {money(publishOut.price_minor, publishOut.currency)}. Your wallet is short by {money(publishOut.shortfall_minor, publishOut.currency)}.</p>
            {publishOut.checkout.url && <p><a className="btn btn-sm btn-primary" href={publishOut.checkout.url} target="_blank" rel="noreferrer">Top up wallet</a></p>}
            <p className="small muted">Publish again once the payment clears.</p>
          </div>
        )}
        {publishOut?.status === "in_review" && <p className="alert" role="status">Paid. Agora is reviewing your sponsored survey; you will be notified. If it is refused you get a refund.</p>}
        {err && <p role="alert" className="alert alert-error">{err}</p>}
        <div className="row">
          {s.status === "draft" && <button type="button" className="btn btn-primary" disabled={busy} onClick={publish}>{s.audience === "agora" && !s.paid ? `Pay and publish` : "Publish"}</button>}
          {["live", "paused", "in_review"].includes(s.status) && <button type="button" className="btn" disabled={busy} onClick={close}>Close now</button>}
          {s.status === "closed" && <button type="button" className="btn btn-sm" disabled={busy} onClick={exportJson}>Download summary (JSON)</button>}
          <ConfirmButton label="Delete survey and answers" disabled={busy} yesLabel="Delete" question="Delete this survey and every answer? This cannot be undone." onConfirm={remove} />
        </div>
      </section>
      <section className="card stack" aria-label="Questions">
        <h2>Questions</h2>
        <ol>{s.questions.map((q) => <li key={q.id}>{q.text} <span className="small muted">({QUESTION_LABELS[q.type]}{q.required ? "" : ", optional"})</span></li>)}</ol>
      </section>
      {s.status !== "draft" && (
        <section aria-label="Results" className="stack">
          <h2>Results</h2>
          <Async state={results}>{(r) => (r ? <ResultsView results={r} /> : null)}</Async>
        </section>
      )}
    </div>
  );
}
