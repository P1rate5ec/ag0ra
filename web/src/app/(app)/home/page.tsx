"use client";
import { BlindSpotCard } from "@/components/Wave2Cards";
import Link from "next/link";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { feed, groups as groupsApi } from "@/lib/api";
import type { FeedStatus } from "@/lib/api/feed";
import { useApi } from "@/lib/useApi";
import { Async, PageHeader } from "@/components/ui";
import { Composer } from "@/components/feed/Composer";
import { FeedList, OfflineNote } from "@/components/feed/FeedList";
import { FeedLinkCard } from "@/components/FeedLink";
import { Glyph } from "@/components/Glyph";
import { useT } from "@/lib/i18n";
import { WhenEnabled } from "@/components/WhenEnabled";
import { readSeen } from "@/lib/feed/seen";

type Tab = "following" | "foryou" | "saved";

export default function HomePage() {
  const t = useT();
  // Home opens on Following (newest first) unless the member chose For you in Settings > Home feed.
  const prefs = useApi(() => feed.preferences());
  const [picked, setTab] = useState<Tab | null>(null);
  const tab: Tab = picked ?? (prefs.data?.home_default === "for_you" ? "foryou" : "following");
  // Your own new posts, shown at once: the feed engine adds a post to timelines in a background job, so the reload
  // right after posting can come back without it (seen on the test server under load).
  const [fresh, setFresh] = useState<FeedStatus[]>([]);
  const timeline = useApi(() => feed.homeTimeline());
  const forYou = useApi(() => feed.forYouTimeline(40, readSeen()));
  const saved = useApi(() => (tab === "saved" ? feed.bookmarks() : Promise.resolve({ items: [], feed_linked: true })), [tab]);
  const sugg = useApi(() => feed.suggestions());
  const current = tab === "following" ? timeline : tab === "foryou" ? forYou : saved;
  // Posting needs a linked feed: show the one-click connect where the composer would be, instead of letting the
  // member write a post that can only fail.
  const unlinked = timeline.data?.feed_linked === false;

  return (
    <>
      <PageHeader title={t("home.title")} subtitle={t("home.subtitle")} />
      <OfflineNote />
      {unlinked ? <FeedLinkCard /> : <Composer onPosted={(_id, st) => {
        if (st) setFresh((f) => [st, ...f.filter((x) => x.id !== st.id)]);
        timeline.reload();
        setTab("following");
      }} />}
      <WhenEnabled module="rosetta"><BlindSpotCard /></WhenEnabled>
      <div className="tabs" role="tablist" aria-label={t("home.feedTabs")}>
        <button role="tab" id="tab-following" aria-controls="panel" aria-selected={tab === "following"} onClick={() => setTab("following")}>{t("home.following")}</button>
        <button role="tab" id="tab-foryou" aria-controls="panel" aria-selected={tab === "foryou"} onClick={() => setTab("foryou")}>{t("home.forYou")}</button>
        <button role="tab" id="tab-saved" aria-controls="panel" aria-selected={tab === "saved"} onClick={() => setTab("saved")}>{t("post.savedTab")}</button>
      </div>
      <div className="stack">
        <section id="panel" role="tabpanel" aria-labelledby={`tab-${tab}`}>
          {tab === "saved" && <p className="small muted">{t("post.savedPrivate")}</p>}
          {tab === "following" && <p className="small muted">{t("home.followingNote")}</p>}
          {tab === "foryou" && forYou.data?.ranker === "personal" && forYou.data.feed_linked !== false && (
            <p className="small muted">
              {forYou.data.cold_start ? <>{t("fy.cold")} <Link href="/profile">{t("fy.coldLink")}</Link>{" "}</>
                : forYou.data.personalized === false ? `${t("fy.off")} ` : `${t("fy.note")} `}
              <Link href="/settings#feed">{t("fy.settingsLink")}</Link>
            </p>
          )}
          {current.data?.feed_linked === false ? <p className="muted">{t("home.notLinked")}</p>
            : <FeedList key={tab} state={current} fresh={tab === "following" ? fresh : undefined} empty={tab === "saved" ? t("post.savedEmpty") : t("post.empty")}
                trackSeen={tab === "foryou" && forYou.data?.ranker === "personal"}
                onReplied={tab === "following" ? timeline.reload : undefined} />}
        </section>
        <aside aria-label={t("home.suggestions")} className="card">
          <h2 className="gh"><Glyph k="bond" />{t("home.suggested")}</h2>
          <Async state={sugg} empty={(d) => d.people.length + d.groups.length === 0}>
            {(d) => (
              <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
                {d.people.map((s) => (
                  <li key={s.user_id} className="spread">
                    <span><Link href={`/profile/${encodeURIComponent(s.user_id)}`}>{s.display_name}</Link>
                      {s.why && <><br /><span className="small muted">{s.why}</span></>}</span>
                    <span className="tag">{t("home.person")}</span>
                  </li>
                ))}
                {d.groups.map((g) => <SuggestedGroup key={g.group_id} g={g} />)}
              </ul>
            )}
          </Async>
        </aside>
      </div>
    </>
  );
}

/** Suggested groups are ones the member is not in yet: join first, then open the chat (a direct link was a 403). */
function SuggestedGroup({ g }: { g: { group_id: string; name: string; status_id?: string | null } }) {
  const t = useT();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  async function join() {
    setBusy(true);
    setErr(null);
    try {
      if (g.status_id) {
        const r = await feed.discuss(g.status_id);
        router.push(`/chats/${encodeURIComponent(r.group_id ?? g.group_id)}`);
      } else {
        await groupsApi.requestJoin(g.group_id);
        setErr(t("home.requestSent"));
      }
    } catch (e) {
      setErr(e instanceof Error ? e.message : t("home.joinFailed"));
    } finally {
      setBusy(false);
    }
  }
  return (
    <li className="stack" style={{ gap: 4 }}>
      <span className="spread">
        <span>{g.name}</span>
        <span className="row">
          <span className="tag">{t("home.group")}</span>
          <button type="button" className="btn btn-sm" onClick={join} disabled={busy} aria-label={t("home.joinNamed", { name: g.name })}>{t("home.join")}</button>
        </span>
      </span>
      {err && <span className="small muted" role="status">{err}</span>}
    </li>
  );
}
