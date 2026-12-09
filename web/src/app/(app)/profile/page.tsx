"use client";
import { useState } from "react";
import { feed, integrations, profile } from "@/lib/api";
import type { Profile } from "@/lib/api/profile";
import { useApi, useQuery } from "@/lib/useApi";
import { invalidate } from "@/lib/queryCache";
import { Async } from "@/components/ui";
import { ProfileView } from "@/components/ProfileView";
import { ProfileEditor } from "@/components/ProfileEditor";
import { RankBadge } from "@/components/Reputation";
import { UnverifiedImportCard } from "@/components/UnverifiedImport";
import { WhenEnabled } from "@/components/WhenEnabled";

export default function MyProfilePage() {
  const p = useQuery(["profile", "me"], () => profile.me());
  const works = useApi(() => (p.data ? integrations.myWorks() : Promise.resolve([])), [p.data?.user_id],
    p.data ? { key: ["works", "me"] } : {});
  const posts = useQuery(["feed", "home", 40], () => feed.home(40));
  const [editing, setEditing] = useState(false);

  return (
    <Async state={p}>
      {(prof) => editing ? (
        <ProfileEditor initial={prof} onCancel={() => setEditing(false)}
          onSaved={(np: Profile) => { p.setData(np); invalidate(["account", "me"]); setEditing(false); }} />
      ) : (
        <>
        <ProfileView p={prof} works={works.data}
          posts={posts.data?.filter((s) => s.author?.user_id === prof.user_id)}
          actions={<button className="btn btn-sm" onClick={() => setEditing(true)}>Edit profile</button>} />
        <UnverifiedImportCard />
        <WhenEnabled module="reputation"><RankBadge userId={prof.user_id} own /></WhenEnabled>
        </>
      )}
    </Async>
  );
}
