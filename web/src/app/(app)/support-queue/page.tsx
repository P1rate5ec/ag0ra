"use client";
import { PageHeader } from "@/components/ui";
import { SupportQueue } from "@/components/help/SupportQueue";

export default function SupportQueuePage() {
  return (
    <>
      <PageHeader title="Support queue" subtitle="Members' support requests. Privacy requests must be answered within 30 days. Moderators only." />
      <SupportQueue />
    </>
  );
}
