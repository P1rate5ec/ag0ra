"use client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { feed } from "@/lib/api/feed";
import { useApi } from "@/lib/useApi";
import { PageHeader } from "@/components/ui";
import { StatusCard } from "@/components/StatusCard";
import { FeedSkeleton, OfflineNote } from "@/components/feed/FeedList";
import { useT } from "@/lib/i18n";

/** One post with the conversation around it: the posts it answers above, the replies below. */
export default function PostPage() {
  const t = useT();
  const params = useParams<{ id: string }>();
  const id = decodeURIComponent(String(params?.id ?? ""));
  const th = useApi(() => feed.thread(id), [id]);
  return (
    <>
      <PageHeader title={t("post.threadTitle")} subtitle={t("post.threadSubtitle")} />
      <p><Link href="/home">{t("post.backHome")}</Link></p>
      <OfflineNote />
      {th.error && !th.data ? (
        <div className="stack">
          <p role="alert" className="alert alert-error">{th.error}</p>
          <button type="button" className="btn btn-sm" onClick={th.reload}>{t("post.retry")}</button>
        </div>
      ) : !th.data ? <FeedSkeleton n={2} /> : (
        <div className="stack thread" key={th.data.status.id}>
          {th.data.ancestors.length > 0 && (
            <section aria-label={t("post.earlier")} className="stack thread-up">
              {th.data.ancestors.map((s) => <StatusCard key={s.id} s={s} />)}
            </section>
          )}
          <StatusCard s={th.data.status} detail onReplied={th.reload} />
          <section aria-label={t("post.replies")} className="stack thread-down">
            {th.data.descendants.length === 0 ? <p className="muted">{t("post.noReplies")}</p>
              : th.data.descendants.map((s) => <StatusCard key={s.id} s={s} onReplied={th.reload} />)}
          </section>
        </div>
      )}
    </>
  );
}
