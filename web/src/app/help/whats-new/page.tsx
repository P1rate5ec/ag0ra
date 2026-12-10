import type { Metadata } from "next";
import { PublicPage } from "@/components/help/PublicPage";
import { WhatsNewList } from "@/components/help/Released";

export const metadata: Metadata = { title: "What's new", description: "Recent changes to Agora." };

export default function WhatsNewPage() {
  return (
    <PublicPage label="What's new">
      <h1>What’s new</h1>
      <p className="lead">Recent changes to Agora, newest first.</p>
      <WhatsNewList />
    </PublicPage>
  );
}
