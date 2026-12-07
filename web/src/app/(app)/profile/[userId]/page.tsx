"use client";
import { useParams } from "next/navigation";
import { useState } from "react";
import Link from "next/link";
import { feed, integrations, profile, requests } from "@/lib/api";
import { account } from "@/lib/api/account";
import { useApi } from "@/lib/useApi";
import { Async } from "@/components/ui";
import { ProfileView } from "@/components/ProfileView";
import { BlockReport } from "@/components/BlockReport";
import { ProfileAssists } from "@/components/Wave2Cards";
import { RankBadge } from "@/components/Reputation";

export default function UserProfilePage() {
  const { userId } = useParams<{ userId: string }>();
  const p = useApi(() => profile.get(userId), [userId]);
  const works = useApi(() => integrations.worksFor(userId), [userId]);
  // TODO(reconcile): no per-user statuses route yet; the home timeline is filtered by author.
  const posts = useApi(() => feed.home(40), []);
  const me = useApi(() => account.me());
  const [sent, setSent] = useState(false);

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
              <button className="btn btn-primary btn-sm" disabled={sent} onClick={async () => { await requests.send(prof.user_id, ""); setSent(true); }}>
                {sent ? "Request sent" : "Connect"}
              </button>
              <BlockReport targetId={prof.user_id} userId={prof.user_id} name={prof.display_name} />
            </div>
          )} />
        <RankBadge userId={prof.user_id} own={me.data?.user_id === prof.user_id} />
        <ProfileAssists userId={prof.user_id} />
        </>
      )}
    </Async>
  );
}
