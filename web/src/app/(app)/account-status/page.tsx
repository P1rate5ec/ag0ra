"use client";
import { PageHeader } from "@/components/ui";
import { AccountStatus } from "@/components/safety/AccountStatus";

export default function AccountStatusPage() {
  return (
    <>
      <PageHeader title="Account status" subtitle="Any moderator decisions about your account, and what happened to reports you made." />
      <AccountStatus />
    </>
  );
}
