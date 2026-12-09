import Link from "next/link";
import { EmptyState, PageHeader } from "./ui";

/** Shown instead of a screen whose feature is not released for this member (it is switched off on the server too). */
export function NotAvailable() {
  return (
    <>
      <PageHeader title="Not available yet" subtitle="This part of Agora is not open yet. Features open in waves, after they are tested." />
      <EmptyState k="search" text="Nothing here for now." />
      <p><Link href="/home" className="btn">Back to Home</Link></p>
    </>
  );
}
