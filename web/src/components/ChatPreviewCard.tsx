"use client";
import Link from "next/link";
import type { ChatConversation } from "@/lib/api/chat";
import { narrowUrl } from "@/lib/chatLinks";
import { Avatar } from "./ui";

const MEMBERSHIP_NOTE: Record<string, string> = {
  pending: "Adding you to this chat…",
  failed: "Could not add you to this chat yet",
  unavailable: "Chat unavailable",
};

/** "3 min ago" style time; the exact time stays in the title and the dateTime attribute. */
export function relativeTime(iso: string, now = Date.now()): string {
  const s = Math.round((new Date(iso).getTime() - now) / 1000);
  const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  const abs = Math.abs(s);
  if (abs < 60) return rtf.format(s, "second");
  if (abs < 3600) return rtf.format(Math.round(s / 60), "minute");
  if (abs < 86400) return rtf.format(Math.round(s / 3600), "hour");
  if (abs < 86400 * 30) return rtf.format(Math.round(s / 86400), "day");
  return new Date(iso).toLocaleDateString();
}

export function unreadLabel(c: Pick<ChatConversation, "unread" | "unread_capped">): string {
  return `${c.unread}${c.unread_capped ? "+" : ""}`;
}

/** One conversation: title, last-message preview, time, unread badge, and a link to the exact conversation in the
 * chat app. Opening it marks it read (`onOpen`), so the badge stays cleared after a reload or from another screen. */
export function ChatPreviewCard({ c, focused, onOpen }: { c: ChatConversation; focused?: boolean; onOpen: (c: ChatConversation) => void }) {
  const last = c.last_message;
  const titleId = `conv-${c.conversation_id.replace(/[^A-Za-z0-9_-]/g, "_")}`;
  const ready = c.membership === "member";
  const who = last ? (last.sender_is_me ? "You" : last.sender_name) : "";
  return (
    <article className={`card spread chat-preview${c.unread ? " unread" : ""}`} aria-labelledby={titleId}
      data-conversation={c.conversation_id} data-focused={focused ? "true" : undefined}
      tabIndex={focused ? -1 : undefined} style={focused ? { outline: "2px solid var(--primary)" } : undefined}>
      <div className="row" style={{ alignItems: "flex-start", minWidth: 0 }}>
        <Avatar name={c.title} />
        <div style={{ minWidth: 0 }}>
          <h3 id={titleId} style={{ margin: 0 }}>
            {c.kind === "group" && c.group_id
              ? <Link href={`/chats/${encodeURIComponent(c.group_id)}`}>{c.title}</Link>
              : c.kind === "dm" && c.user_ids.length === 1
                ? <Link href={`/profile/${encodeURIComponent(c.user_ids[0]!)}`}>{c.title}</Link>
                : c.title}
            {c.unread > 0 && <> <span className="badge" aria-label={`${unreadLabel(c)} unread`}>{unreadLabel(c)}</span></>}
          </h3>
          {last ? (
            <p className="small" style={{ margin: "4px 0 0" }} data-testid="chat-preview">
              {last.hidden === "blocked" ? <span className="muted">Message hidden (blocked)</span>
                : <>{who && <strong>{who}: </strong>}<span>{last.preview}</span></>}
              {last.at && <> <span className="muted">· <time dateTime={last.at} title={new Date(last.at).toLocaleString()}>{relativeTime(last.at)}</time></span></>}
            </p>
          ) : (
            <p className="small muted" style={{ margin: "4px 0 0" }}>
              {!ready ? MEMBERSHIP_NOTE[c.membership] : c.available ? "No messages yet" : "Preview unavailable right now"}
            </p>
          )}
          {ready && last?.topic && c.latest_narrow && (
            <p className="small muted" style={{ margin: "2px 0 0" }}>
              in <a href={narrowUrl(c.latest_narrow, c.latest_url)} target="_blank" rel="noreferrer" onClick={() => onOpen(c)}>{last.topic}</a>
            </p>
          )}
        </div>
      </div>
      {ready
        ? <a className="btn btn-sm" href={narrowUrl(c.narrow, c.url)} target="_blank" rel="noreferrer" onClick={() => onOpen(c)}>
            Open{" "}<span className="sr-only">conversation: {c.title}</span>
          </a>
        : <span className="tag" role="status">{c.membership === "failed" ? "Needs retry" : "Setting up"}</span>}
    </article>
  );
}
