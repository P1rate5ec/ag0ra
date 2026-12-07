"use client";
import Link from "next/link";
import { notifications } from "@/lib/api";
import { notificationLink } from "@/lib/api/notifications";
import { useApi } from "@/lib/useApi";
import { useState } from "react";
import { Async, PageHeader, timeAgo } from "@/components/ui";
import { Glyph } from "@/components/Glyph";
import { useT } from "@/lib/i18n";

const SOURCE_LABEL = { agora: "notif.source.agora", chat: "notif.source.chat", feed: "notif.source.feed" } as const;

export default function NotificationsPage() {
  const t = useT();
  const [next, setNext] = useState<string | null>(null);
  const list = useApi(async () => {
    const page = await notifications.page();
    setNext(page.next_before ?? null);
    return page.items;
  });
  async function older() {
    const page = await notifications.page(next);
    setNext(page.next_before ?? null);
    list.setData([...(list.data ?? []), ...page.items]);
  }
  async function readAll() {
    await notifications.markAllRead();
    list.setData((list.data ?? []).map((n) => ({ ...n, read: true })));
  }
  async function read(id: string) {
    await notifications.markRead(id);
    list.setData((list.data ?? []).map((n) => (n.id === id ? { ...n, read: true } : n)));
  }
  return (
    <>
      <PageHeader title={t("notif.title")} subtitle={t("notif.subtitle")}
        actions={<button className="btn btn-sm" onClick={readAll}>{t("notif.markAll")}</button>} />
      <Async state={list} empty={(d) => d.length === 0}>
        {(items) => (
          <ul className="stack plain">
            {items.map((n) => (
              <li key={n.id} className={`card${n.read ? "" : " unread"}`}>
                <div className="spread">
                  <div className="row">
                    <span className="tag">{t(SOURCE_LABEL[n.source])}</span>
                    <strong>{notificationLink(n) ? <Link href={notificationLink(n)!}>{n.title}</Link> : n.title}</strong>
                    {!n.read && <span className="tag tag-status tag-new"><Glyph k="new" size="sm" />{t("notif.new")}<span className="sr-only">{t("notif.unread")}</span></span>}
                  </div>
                  <span className="small muted">{timeAgo(n.created_at)}</span>
                </div>
                <p className="small note-body">{n.body}</p>
                {!n.read && <button className="btn btn-sm btn-ghost" onClick={() => read(n.id)}>{t("notif.markRead")}<span className="sr-only">: {n.title}</span></button>}
              </li>
            ))}
          </ul>
        )}
      </Async>
      {next && <div className="row" style={{ marginTop: 12 }}><button className="btn btn-sm" onClick={() => void older()}>{t("notif.older")}</button></div>}
    </>
  );
}
