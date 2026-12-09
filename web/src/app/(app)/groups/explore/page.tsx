"use client";
import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { PageHeader } from "@/components/ui";
import { GroupDirectory } from "@/components/groups/GroupDirectory";

/** /groups/explore?q= : the public group directory (plan Phase 2 item 6). */
export default function ExploreGroupsPage() {
  return (
    <>
      <PageHeader title="Find a group" subtitle="Public groups you can ask to join. Private groups are invite only." />
      <Suspense fallback={<p className="muted">Loading…</p>}>
        <Directory />
      </Suspense>
    </>
  );
}

function Directory() {
  const params = useSearchParams();
  return <GroupDirectory initialQuery={params.get("q") ?? ""} />;
}
