"use client";
import { useEffect, useState } from "react";
import { chat, type ChatAccount, type ChatConversation, type ChatOverview } from "@/lib/api/chat";
import { useApi } from "@/lib/useApi";
import { ChatPreviewCard } from "./ChatPreviewCard";
import { Glyph } from "./Glyph";

/** Chat account set-up state: pending / failed with retry. Nothing is shown when the account is ready. */
export function ChatSetupStatus({ account, onRetried }: { account: ChatAccount; onRetried: () => void }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  if (account.status === "ready") return null;
  async function retry() {
    setBusy(true);
    setMsg(null);
    try {
      const r = await chat.retry();
      setMsg(r.account.queued || r.channels_requeued ? "Retrying now. This can take a minute."
        : r.account.retry_after ? `Please wait ${r.account.retry_after} seconds before trying again.` : "Nothing to retry.");
      onRetried();
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Could not retry");
    } finally {
      setBusy(false);
    }
  }
  const text = account.status === "failed" ? "We could not set up your chat account yet."
    : account.status === "pending" ? "Your chat account is being set up. Conversations appear here when it is ready."
      : "Chat is not available for this account.";
  return (
    <div className={`alert${account.status === "failed" ? " alert-error" : ""}`} role="status" data-testid="chat-setup">
      <p style={{ margin: 0 }}>{text}</p>
      {account.can_retry && <button type="button" className="btn btn-sm" onClick={retry} disabled={busy}>{busy ? "Retrying…" : "Retry set-up"}</button>}
      {msg && <p className="small" style={{ margin: "4px 0 0" }}>{msg}</p>}
    </div>
  );
}

/** Recent conversations (groups + DMs) with previews, unread counts and exact deep links. `focus` = a conversation id
 * to land on (from a notification or another screen: `/chats?c=<id>`). */
export function ChatList({ focus }: { focus?: string | null }) {
  const ov = useApi(() => chat.conversations());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const data = ov.data;
  const focusMissing = Boolean(focus && data && !data.conversations.some((c) => c.conversation_id === focus));
  const extra = useApi(() => (focusMissing && focus ? chat.conversation(focus).then((r) => r.conversation).catch(() => null)
    : Promise.resolve(null)), [focusMissing, focus]);

  useEffect(() => {
    if (!focus || !data) return;
    const el = document.querySelector<HTMLElement>(`[data-conversation="${CSS.escape(focus)}"]`);
    el?.focus();
    el?.scrollIntoView?.({ block: "center" });
  }, [focus, data, extra.data]);

  function patch(next: ChatOverview) {
    ov.setData(next);
  }
  function opened(c: ChatConversation) {
    if (!data || !c.last_message || c.unread === 0) return;
    const conversations = data.conversations.map((x) => (x.conversation_id === c.conversation_id ? { ...x, unread: 0, unread_capped: false } : x));
    patch({ ...data, conversations, total_unread: conversations.reduce((n, x) => n + x.unread, 0) });
    chat.markRead(c.conversation_id, c.last_message.id).catch(() => {
      setError("Could not save that you read this conversation. It may show as unread again.");
      ov.reload();
    });
  }
  async function readAll() {
    setBusy(true);
    setError(null);
    try {
      await chat.readAll();
      ov.reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not mark everything read");
    } finally {
      setBusy(false);
    }
  }

  const list = data ? [...(extra.data ? [extra.data] : []), ...data.conversations] : [];
  return (
    <section aria-labelledby="recent-h" aria-busy={ov.fetching}>
      <div className="spread">
        <h2 id="recent-h" className="gh"><Glyph k="talk" />Recent conversations
          {data && data.total_unread > 0 && <> <span className="badge" aria-label={`${data.total_unread} unread in total`}>{data.total_unread}</span></>}
        </h2>
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={ov.reload} disabled={ov.fetching}>Refresh</button>
          {data && data.total_unread > 0 && <button type="button" className="btn btn-sm" onClick={readAll} disabled={busy}>Mark all read</button>}
        </div>
      </div>
      {error && <p role="alert" className="alert alert-error">{error}</p>}
      {ov.loading && <p className="muted" role="status">Loading conversations…</p>}
      {ov.error && !data && (
        <div role="alert" className="alert alert-error">
          <p style={{ margin: 0 }}>Could not load your conversations: {ov.error}</p>
          <button type="button" className="btn btn-sm" onClick={ov.reload}>Try again</button>
        </div>
      )}
      {data && <ChatSetupStatus account={data.account} onRetried={ov.reload} />}
      {data?.engine === "unreachable" && (
        <div role="alert" className="alert">
          <p style={{ margin: 0 }}>Chat is not answering right now, so previews and unread counts are missing.</p>
          <button type="button" className="btn btn-sm" onClick={ov.reload}>Try again</button>
        </div>
      )}
      {data && data.unread_source === "agora" && data.total_unread > 0 && (
        <p className="small muted">Unread counts show messages since you last opened a conversation from Agora or replied in it.</p>
      )}
      {data && list.length === 0 && data.account.status === "ready" && (
        <p className="muted">No conversations yet. Create a group, or connect with someone to start a direct message.</p>
      )}
      {list.map((c) => <ChatPreviewCard key={c.conversation_id} c={c} focused={c.conversation_id === focus} onOpen={opened} />)}
    </section>
  );
}
