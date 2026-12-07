"use client";
import { useState } from "react";
import { FEED_LINK_REASONS, feedLink } from "@/lib/api/account";
import { useApi } from "@/lib/useApi";
import { Glyph } from "@/components/Glyph";

/** Connects the member's Agora feed. The page sends the browser to the address the API returns, then back to the web root. */
export function FeedLinkCard({ result }: { result?: { feed: string; reason?: string } | null }) {
  const status = useApi(() => feedLink.status());
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const linked = status.data?.linked ?? false;
  async function connect() {
    setBusy(true);
    setErr(null);
    try {
      const { authorize_url } = await feedLink.start();
      window.location.assign(authorize_url);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not start connecting your feed");
      setBusy(false);
    }
  }
  return (
    <section className="card stack" aria-labelledby="feed-link-h">
      <h2 id="feed-link-h" className="gh"><Glyph k="voice" />Connect your feed</h2>
      <p className="small muted">Your feed is where you post and follow other researchers. Connecting lets Agora show your feed here and share posts for you when you ask.</p>
      {result?.feed === "linked" && <p role="status" className="alert">Your feed is connected.</p>}
      {result?.feed === "error" && (
        <p role="alert" className="alert alert-error">{FEED_LINK_REASONS[result.reason ?? ""] ?? "We could not connect your feed. Please try again."}</p>
      )}
      {status.error ? <p role="alert" className="alert alert-error">Could not check your feed: {status.error}</p>
        : status.loading ? <p className="muted" aria-live="polite">Checking…</p>
        : <p role="status" className="small">{linked ? "Status: connected." : "Status: not connected yet."}</p>}
      {err && <p role="alert" className="alert alert-error">{err}</p>}
      {!linked && !status.loading && (
        <div className="row"><button type="button" className="btn btn-primary btn-sm" disabled={busy} onClick={() => void connect()}>
          {busy ? "Opening…" : "Connect your feed"}</button></div>
      )}
    </section>
  );
}
