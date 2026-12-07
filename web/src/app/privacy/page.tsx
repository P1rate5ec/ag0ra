import type { Metadata } from "next";
import { PRIVACY } from "@/content/legal/privacy";
import { LegalDocument } from "@/components/help/LegalDocument";
import { PublicPage } from "@/components/help/PublicPage";

export const metadata: Metadata = { title: "Privacy policy (draft)", robots: { index: false, follow: true } };

export default function Page() {
  return (
    <PublicPage label="Privacy">
      <LegalDocument doc={PRIVACY} />
    </PublicPage>
  );
}
