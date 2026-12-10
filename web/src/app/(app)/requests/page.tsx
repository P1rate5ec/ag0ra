"use client";
import Link from "next/link";
import { useState } from "react";
import { requests } from "@/lib/api";
import type { ConnectRequest, Interview } from "@/lib/api/requests";
import { useQuery } from "@/lib/useApi";
import { invalidate } from "@/lib/queryCache";
import { dmUrl } from "@/lib/chatLinks";
import { Async, Avatar, PageHeader, StatusTag, timeAgo } from "@/components/ui";

export default function RequestsPage() {
  const [box, setBox] = useState<"incoming" | "outgoing">("incoming");
  const list = useQuery(["requests", box], () => requests.list(box));
  // Accepted requests leave the pending lists, so both sides find their intro call (and its link) here.
  const calls = useQuery(["requests", "interviews"], () => requests.interviews());

  const [err, setErr] = useState<string | null>(null);
  async function act(r: ConnectRequest, action: "accept" | "decline" | "withdraw") {
    setErr(null);
    let updated: ConnectRequest;
    try {
      updated = await requests[action](r.id);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not update the request. Try again.");
      return;
    }
    list.setData((list.data ?? []).map((x) => (x.id === r.id ? updated : x)));
    // An accepted request is a new connection (Chats, group invites) and an intro call.
    if (action === "accept") invalidate(["connections"], ["requests", "interviews"], ["groups"]);
  }

  // A call already shown under its accepted request card below is not listed twice.
  const onCards = new Set((list.data ?? []).map((r) => r.interview?.id).filter(Boolean));
  const introCalls = (calls.data ?? []).filter((iv) => iv.kind === "pair" && iv.jitsi_url && !onCards.has(iv.id));

  return (
    <>
      <PageHeader title="Requests" subtitle="Only accepted requests open a chat. You can block or report from any profile." />
      {introCalls.length > 0 && (
        <section aria-label="Intro calls" className="stack">
          {introCalls.map((iv) => (
            <article key={iv.id} className="card stack">
              <strong>{iv.other_display_name ?? "Intro call"}</strong>
              <InterviewBox iv={iv} />
            </article>
          ))}
        </section>
      )}
      <div className="tabs" role="tablist" aria-label="Request box">
        {(["incoming", "outgoing"] as const).map((b) => (
          <button key={b} role="tab" aria-selected={box === b} onClick={() => setBox(b)}>{b === "incoming" ? "Incoming" : "Outgoing"}</button>
        ))}
      </div>
      {err && <p role="alert" className="alert alert-error">{err}</p>}
      <Async state={list} empty={(d) => d.length === 0}>
        {(items) => items.map((r) => {
          const other = box === "incoming" ? r.from_user : r.to_user;
          return (
            <article key={r.id} className="card stack">
              <div className="spread">
                <div className="row">
                  <Avatar name={other.display_name} />
                  <Link href={`/profile/${encodeURIComponent(other.user_id)}`}><strong>{other.display_name}</strong></Link>
                </div>
                <span className="row"><StatusTag status={r.status} /><span className="small muted">{timeAgo(r.created_at)}</span></span>
              </div>
              {r.note && <blockquote style={{ margin: 0 }} className="why">{r.note}</blockquote>}
              {r.status === "pending" ? (
                <div className="row">
                  {box === "incoming" ? (
                    <>
                      <button className="btn btn-primary btn-sm" onClick={() => act(r, "accept")}>Accept</button>
                      <button className="btn btn-sm" onClick={() => act(r, "decline")}>Decline</button>
                    </>
                  ) : (
                    <button className="btn btn-sm" onClick={() => act(r, "withdraw")}>Withdraw</button>
                  )}
                </div>
              ) : (
                <div className="stack">
                  <p className="small muted" role="status" style={{ margin: 0 }}>
                    {r.status === "accepted" ? "A private chat with starter questions is open in Chats." : `This request was ${r.status}.`}
                  </p>
                  {r.interview && <InterviewBox iv={r.interview} />}
                </div>
              )}
            </article>
          );
        })}
      </Async>
    </>
  );
}

/** The Agora call page (/meet/<kind>/<ref>) opens in this tab: the session lives in sessionStorage, which a
 * noopener tab does not get, so a new tab would land on sign-in instead of the call. Other links: a new tab. */
function callTarget(url: string): { target?: string; rel?: string } {
  return /\/meet\/[^/?#]+\/[^/?#]+$/.test(url) ? {} : { target: "_blank", rel: "noreferrer" };
}

function InterviewBox({ iv }: { iv: Interview }) {
  const [rated, setRated] = useState<string | null>(null);
  async function rate(goodFit: boolean) {
    try {
      await requests.rateInterview(iv.id, goodFit);
      setRated("Thanks, your rating helps matching.");
    } catch (e) {
      setRated(e instanceof Error ? e.message : "Could not save rating");
    }
  }
  return (
    <div className="alert stack">
      <strong>Intro call</strong>
      {iv.conversation_id && <a href={dmUrl(iv.conversation_id)} target="_blank" rel="noreferrer">Open the intro chat</a>}
      {iv.jitsi_url && <a href={iv.jitsi_url} {...callTarget(iv.jitsi_url)}>Join the video call</a>}
      <div className="row">
        <span className="small">After the call: good fit?</span>
        <button type="button" className="btn btn-sm" onClick={() => rate(true)} disabled={!!rated}>Yes</button>
        <button type="button" className="btn btn-sm" onClick={() => rate(false)} disabled={!!rated}>Not really</button>
      </div>
      {rated && <p role="status" className="small muted" style={{ margin: 0 }}>{rated}</p>}
    </div>
  );
}
