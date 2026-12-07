"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { feed } from "@/lib/api/feed";
import type { FeedStatus } from "@/lib/api/feed";
import { Avatar, timeAgo } from "./ui";
import { CodeText } from "./CodeBlock";

/** A feed post as returned by /v1/feed (plain text, never rendered as HTML; ``` fences and `inline` show as code). */
export function StatusCard({ s }: { s: FeedStatus }) {
  const name = s.author?.display_name ?? s.account_id;
  const router = useRouter();
  async function discuss() {
    const g = await feed.discuss(s.id);
    const id = g.group_id ?? g.id;
    if (id) router.push(`/chats/${encodeURIComponent(id)}`);
  }
  return (
    <article className="card post">
      <div className="post-head">
        <span className="who">
          <Avatar name={name} />
          <strong className="name">{s.author ? <Link href={`/profile/${encodeURIComponent(s.author.user_id)}`}>{name}</Link> : name}</strong>
        </span>
        <span className="row">
          {s.in_network === false && <span className="tag">Suggested</span>}
          <time className="lbl" dateTime={s.created_at}>{timeAgo(s.created_at)}</time>
        </span>
      </div>
      <CodeText text={s.text} className="post-body" />
      <div className="post-acts lbl">
        <span>{s.replies ?? 0} replies</span><span>{s.reblogs ?? 0} boosts</span><span>{s.favourites ?? 0} likes</span>
        {s.discuss_group_id
          ? <Link href={`/chats/${encodeURIComponent(s.discuss_group_id)}`}>Discussion group</Link>
          : <button type="button" className="btn btn-sm btn-ghost" onClick={discuss}>Discuss<span className="sr-only"> this post in a group</span></button>}
        {s.url && <a href={s.url} target="_blank" rel="noreferrer">Open in feed</a>}
      </div>
    </article>
  );
}
