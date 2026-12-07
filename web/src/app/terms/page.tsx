import type { Metadata } from "next";
import { TERMS } from "@/content/legal/terms";
import { LegalDocument } from "@/components/help/LegalDocument";
import { PublicPage } from "@/components/help/PublicPage";

export const metadata: Metadata = { title: "Terms of Service (draft)", robots: { index: false, follow: true } };

export default function Page() {
  return (
    <PublicPage label="Terms">
      <LegalDocument doc={TERMS} />
    </PublicPage>
  );
}
