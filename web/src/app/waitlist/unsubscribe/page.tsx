import type { Metadata } from "next";
import { PublicPage } from "@/components/help/PublicPage";
import { TokenAction } from "@/components/waitlist/TokenAction";

// The link carries its token in the #fragment; no-referrer keeps even the page path out of other sites' logs.
export const metadata: Metadata = { title: "Leave the waitlist", robots: { index: false, follow: false }, referrer: "no-referrer" };

export default function Page() {
  return (
    <PublicPage label="Waitlist">
      <TokenAction kind="unsubscribe" />
    </PublicPage>
  );
}
