"use client";
import { useParams } from "next/navigation";
import { useState } from "react";
import Link from "next/link";
import { feed, integrations, profile, requests } from "@/lib/api";
import { account } from "@/lib/api/account";
import { useQuery } from "@/lib/useApi";
import { invalidate } from "@/lib/queryCache";
import { Async } from "@/components/ui";
import { ProfileView } from "@/components/ProfileView";
import { BlockReport } from "@/components/BlockReport";
import { ProfileAssists } from "@/components/Wave2Cards";
import { RankBadge } from "@/components/Reputation";
import { WhenEnabled } from "@/components/WhenEnabled";

export default function UserProfilePage() {
  const { userId } = useParams<{ userId: string }>();
  const p = useQuery(["profile", userId], () => profile.get(userId));
  const works = useQuery(["works", userId], () => integrations.worksFor(userId));
  // TODO(reconcile): no per-user statuses route yet; the home timeline is filtered by author.
  const posts = useQuery(["feed", "home", 40], () => feed.home(40));
  const me = useQuery(["account", "me"], () => account.me());
  const [sent, setSent] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  async function connect(userId: string) {
    setErr(null);
    try {
      await requests.send(userId, "");
      setSent(true);
      invalidate(["requests"]);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not send the request. Try again.");
    }
  }

  return (
    <Async state={p}>
      {(prof) => (
        <>
        <ProfileView p={prof} works={works.data}
          posts={posts.data?.filter((s) => s.author?.user_id === prof.user_id)}
          actions={me.data?.user_id === prof.user_id ? (  // your own profile: no Connect/Block/Report (review #19)
            <Link className="btn btn-sm" href="/profile">Edit profile</Link>
          ) : me.data && (
            <div className="stack" style={{ alignItems: "flex-end" }}>
              <button className="btn btn-primary btn-sm" disabled={sent} onClick={() => void connect(prof.user_id)}>
                {sent ? "Request sent" : "Connect"}
              </button>
              {err && <p role="alert" className="small alert-error">{err}</p>}
              <BlockReport targetId={prof.user_id} userId={prof.user_id} name={prof.display_name} />
            </div>
          )} />
        <WhenEnabled module="reputation"><RankBadge userId={prof.user_id} own={me.data?.user_id === prof.user_id} /></WhenEnabled>
        <WhenEnabled module="assists"><ProfileAssists userId={prof.user_id} /></WhenEnabled>
        </>
      )}
    </Async>
  );
}
