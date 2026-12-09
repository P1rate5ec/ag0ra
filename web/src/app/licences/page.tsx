import type { Metadata } from "next";
import { PublicPage } from "@/components/help/PublicPage";
import { SourceOffer } from "@/components/help/SourceOffer";

export const metadata: Metadata = { title: "Source code and licences", robots: { index: false, follow: true } };

export default function LicencesPage() {
  return (
    <PublicPage label="Source code">
      <SourceOffer />
    </PublicPage>
  );
}
