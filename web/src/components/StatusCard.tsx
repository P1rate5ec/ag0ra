"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { feed } from "@/lib/api/feed";
import type { FeedMedia, FeedState, FeedStatus } from "@/lib/api/feed";
import { useT } from "@/lib/i18n";
import { Avatar, timeAgo } from "./ui";
import { CodeText } from "./CodeBlock";
import { ConfirmButton } from "./Confirm";
import { Composer } from "./feed/Composer";
import { LessNote, WhyThisPost } from "./feed/WhyThisPost";
import { Glyph } from "./Glyph";
import { ReportPostForm } from "./feed/ReportPost";

type Toggle = "like" | "repost" | "bookmark";
const FIELD: Record<Toggle, { on: "favourited" | "reblogged" | "bookmarked"; count?: "favourites" | "reblogs" }> = {
  like: { on: "favourited", count: "favourites" },
  repost: { on: "reblogged", count: "reblogs" },
  bookmark: { on: "bookmarked" },
};

/** A feed post as returned by /v1/feed (plain text, never rendered as HTML; ``` fences and `inline` show as code).
 * Like, repost and bookmark update at once and roll back, with a message, if the server refuses. */
export function StatusCard({ s: initial, onRemoved, onReplied, detail = false }: {
  s: FeedStatus;
  onRemoved?: (id: string) => void;
  onReplied?: (statusId: string) => void;
  /** On the post's own page: no "open thread" link, and the content warning starts open. */
  detail?: boolean;
}) {
  const t = useT();
  const router = useRouter();
  const [s, setS] = useState<FeedStatus>(initial);
  const [pending, setPending] = useState<Set<Toggle>>(new Set());
  const [err, setErr] = useState<string | null>(null);
  const [replying, setReplying] = useState(false);
  const [reporting, setReporting] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  // The reply box (and its own message) closes once the reply is posted, so the card says so itself.
  const [replied, setReplied] = useState(false);
  const [open, setOpen] = useState(detail || !initial.spoiler_text);
  // For you feedback given on this card ("less" folds the card into a note with Undo).
  const [feedback, setFeedback] = useState<"less" | "more" | null>(null);
  // A reloaded list brings fresh counts and state from the server (adjust state on a new prop, no effect needed).
  const [seen, setSeen] = useState(initial);
  if (seen !== initial) {
    setSeen(initial);
    setS(initial);
  }
  const name = s.author?.display_name ?? t("post.someone");
  const canRepost = (s.visibility ?? "public") === "public" || s.visibility === "unlisted";

  async function toggle(kind: Toggle) {
    if (pending.has(kind)) return;
    const f = FIELD[kind];
    const was = { on: !!s[f.on], count: f.count ? (s[f.count] ?? 0) : 0 };
    const on = !was.on;
    // Optimistic: show the change now, put this one action back if the server says no. Each action is separate, so
    // liking and saving in quick succession both go through.
    setS((x) => ({ ...x, [f.on]: on, ...(f.count ? { [f.count]: Math.max(0, (x[f.count] ?? 0) + (on ? 1 : -1)) } : {}) }));
    setPending((p) => new Set(p).add(kind));
    setErr(null);
    try {
      const call = kind === "like" ? feed.like : kind === "repost" ? feed.repost : feed.bookmark;
      const st: FeedState = await call(s.id, on);
      setS((x) => ({ ...x, [f.on]: st[f.on], ...(f.count ? { [f.count]: st[f.count] } : {}) }));
    } catch (e) {
      setS((x) => ({ ...x, [f.on]: was.on, ...(f.count ? { [f.count]: was.count } : {}) }));
      setErr(`${t(`post.failed.${kind}`)} ${e instanceof Error ? e.message : ""}`.trim());
    } finally {
      setPending((p) => { const n = new Set(p); n.delete(kind); return n; });
    }
  }

  async function discuss() {
    setErr(null);
    try {
      const g = await feed.discuss(s.id);
      const id = g.group_id ?? g.id;
      if (id) router.push(`/chats/${encodeURIComponent(id)}`);
    } catch (e) {
      setErr(e instanceof Error ? e.message : t("post.failed.discuss"));
    }
  }

  async function remove() {
    setErr(null);
    try {
      await feed.remove(s.id);
      onRemoved?.(s.id);
    } catch (e) {
      setErr(e instanceof Error ? e.message : t("post.failed.delete"));
    }
  }

  const threadHref = `/home/post/${encodeURIComponent(s.id)}`;
  if (feedback === "less") return <LessNote statusId={s.id} onUndo={() => setFeedback(null)} />;
  return (
    <article className="card post" aria-labelledby={`p-${s.id}-who`}>
      {(s.boosted_by || s.timeline_id) && (
        <p className="lbl post-boost"><Glyph k="again" />{t("post.repostedBy", { name: s.boosted_by?.display_name ?? t("post.someone") })}</p>
      )}
      {s.in_reply_to_id && !detail && (
        <p className="lbl post-boost"><Glyph k="answer" />
          <Link href={`/home/post/${encodeURIComponent(s.in_reply_to_id)}`}>{t("post.inReply")}</Link></p>
      )}
      <div className="post-head">
        <span className="who" id={`p-${s.id}-who`}>
          <Avatar name={name} />
          <strong className="name">{s.author ? <Link href={`/profile/${encodeURIComponent(s.author.user_id)}`}>{name}</Link> : name}</strong>
        </span>
        <span className="row">
          {s.in_network === false && <span className="tag">{t("post.suggested")}</span>}
          {s.visibility && s.visibility !== "public" && <span className="tag" title={t(`post.audHelp.${s.visibility}`)}>{t(`post.aud.${s.visibility}`)}</span>}
          {detail ? <time className="lbl" dateTime={s.created_at}>{timeAgo(s.created_at)}</time>
            : <Link className="lbl post-time" href={threadHref}><time dateTime={s.created_at}>{timeAgo(s.created_at)}</time><span className="sr-only"> {t("post.openThread")}</span></Link>}
        </span>
      </div>
      {s.spoiler_text ? (
        <div className="post-cw">
          <p className="post-cw-text"><span className="tag">{t("post.cwTag")}</span> {s.spoiler_text}</p>
          <button type="button" className="btn btn-sm btn-ghost" aria-expanded={open} aria-controls={`p-${s.id}-body`}
            onClick={() => setOpen((v) => !v)}>{open ? t("post.hide") : t("post.show")}</button>
        </div>
      ) : null}
      <div id={`p-${s.id}-body`} hidden={!open}>
        {s.text && <CodeText text={s.text} className="post-body" />}
        {s.media && s.media.length > 0 && <MediaGrid media={s.media} />}
      </div>
      <div className="post-acts" role="group" aria-label={t("post.actions")}>
        <button type="button" className="act" aria-expanded={replying} onClick={() => { setReplied(false); setReplying((v) => !v); }}>
          <Glyph k="answer" />{t("post.reply")} <span className="n">{s.replies ?? 0}</span>
        </button>
        <button type="button" className="act" aria-pressed={!!s.favourited} disabled={pending.has("like")} onClick={() => toggle("like")}>
          <Glyph k="star" />{s.favourited ? t("post.liked") : t("post.like")} <span className="n">{s.favourites ?? 0}</span>
        </button>
        <button type="button" className="act" aria-pressed={!!s.reblogged} disabled={pending.has("repost") || (!canRepost && !s.reblogged)}
          title={canRepost ? undefined : t("post.noRepost")} onClick={() => toggle("repost")}>
          <Glyph k="again" />{s.reblogged ? t("post.reposted") : t("post.repost")} <span className="n">{s.reblogs ?? 0}</span>
        </button>
        <button type="button" className="act" aria-pressed={!!s.bookmarked} disabled={pending.has("bookmark")} onClick={() => toggle("bookmark")}
          title={t("post.bookmarkPrivate")}>
          <Glyph k="shelf" />{s.bookmarked ? t("post.saved") : t("post.save")}
        </button>
        {s.discuss_group_id
          ? <Link className="act" href={`/chats/${encodeURIComponent(s.discuss_group_id)}`}>{t("post.discussion")}</Link>
          : <button type="button" className="act" onClick={discuss}>{t("post.discuss")}<span className="sr-only"> {t("post.discussHint")}</span></button>}
        {!detail && <Link className="act" href={threadHref}>{t("post.thread")}</Link>}
        {!s.mine && !note && (
          <button type="button" className="act" aria-expanded={reporting} aria-label={`${t("post.report")} ${t("post.reportHint", { name })}`}
            onClick={() => setReporting((v) => !v)}>{t("post.report")}</button>
        )}
        {s.mine && <ConfirmButton label={t("post.delete")} question={t("post.deleteAsk")} yesLabel={t("post.delete")} onConfirm={remove} className="btn-sm act" />}
      </div>
      {s.why && !s.mine && !detail && <WhyThisPost statusId={s.id} why={s.why} name={name} feedback={feedback} onFeedback={setFeedback} />}
      <p className="sr-only" aria-live="polite">{pending.size ? t("post.working") : ""}</p>
      {err && <p role="alert" className="alert alert-error small">{err}</p>}
      {reporting && <ReportPostForm statusId={s.id} onDone={(m) => { setReporting(false); setNote(m); }} />}
      {note && <p role="status" className="small muted">{note}</p>}
      {replied && <p role="status" className="small muted">{t("post.replied")}</p>}
      {replying && (
        <Composer replyTo={s.id} parentAudience={s.visibility} autoFocus onCancel={() => setReplying(false)}
          onPosted={(id) => { setReplying(false); setReplied(true); setS((x) => ({ ...x, replies: (x.replies ?? 0) + 1 })); onReplied?.(id); }} />
      )}
    </article>
  );
}

/** Photos with their ALT text. Images load from the feed's media host (allowed in the CSP's img-src). */
export function MediaGrid({ media }: { media: FeedMedia[] }) {
  const t = useT();
  return (
    <ul className={`post-media n${Math.min(media.length, 4)}`} aria-label={t("post.photos")}>
      {media.map((m) => (
        <li key={m.id}>
          {m.type === "video" || m.type === "gifv" ? (
            <video src={m.url} controls={m.type === "video"} autoPlay={false} loop={m.type === "gifv"} muted playsInline aria-label={m.description || t("post.noAlt")} />
          ) : (
            <a href={m.url} target="_blank" rel="noreferrer noopener">
              {/* eslint-disable-next-line @next/next/no-img-element -- remote media from the feed engine; next/image would proxy it */}
              <img src={m.preview_url || m.url} alt={m.description || t("post.noAlt")} loading="lazy" referrerPolicy="no-referrer" />
            </a>
          )}
          {m.description && <details className="alt-note"><summary className="lbl">ALT</summary><p className="small">{m.description}</p></details>}
        </li>
      ))}
    </ul>
  );
}
