"use client";
import { useParams } from "next/navigation";
import { PageHeader } from "@/components/ui";
import { JoinGroupForm } from "@/components/GroupMembership";
import { decodeRef } from "@/lib/groupLink";

/** Landing page of a shared group link (audit Kimi M10): `/join/<signed token>` (an admin's invite link: preview, then
 * join at once) or `/join/<group id>` (a public group or an older link: ask to join, an admin approves). Signed-out
 * visitors are sent to sign in and brought back here by the app shell. */
export default function JoinGroupPage() {
  const { groupId } = useParams<{ groupId: string }>();
  return (
    <>
      <PageHeader title="Join a group" subtitle="Someone shared a group link with you. See the group before you join." />
      <JoinGroupForm initialRef={decodeRef(groupId)} fromLink />
    </>
  );
}
