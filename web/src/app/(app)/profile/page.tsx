"use client";
import { useState } from "react";
import { feed, integrations, profile } from "@/lib/api";
import type { Profile } from "@/lib/api/profile";
import { useApi } from "@/lib/useApi";
import { Async } from "@/components/ui";
import { ProfileView } from "@/components/ProfileView";
import { ProfileEditor } from "@/components/ProfileEditor";
import { RankBadge } from "@/components/Reputation";

export default function MyProfilePage() {
  const p = useApi(() => profile.me());
  const works = useApi(() => (p.data ? integrations.myWorks() : Promise.resolve([])), [p.data?.user_id]);
  const posts = useApi(() => feed.home(40));
  const [editing, setEditing] = useState(false);

  return (
    <Async state={p}>
      {(prof) => editing ? (
        <ProfileEditor initial={prof} onCancel={() => setEditing(false)}
          onSaved={(np: Profile) => { p.setData(np); setEditing(false); }} />
      ) : (
        <>
        <ProfileView p={prof} works={works.data}
          posts={posts.data?.filter((s) => s.author?.user_id === prof.user_id)}
          actions={<button className="btn btn-sm" onClick={() => setEditing(true)}>Edit profile</button>} />
        <RankBadge userId={prof.user_id} own />
        </>
      )}
    </Async>
  );
}
