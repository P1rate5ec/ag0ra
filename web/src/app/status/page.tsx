import type { Metadata } from "next";
import { PublicPage } from "@/components/help/PublicPage";
import { StatusBoard } from "@/components/help/StatusBoard";

export const metadata: Metadata = { title: "Status", description: "Is Agora working right now?" };

export default function StatusPage() {
  return (
    <PublicPage label="Status">
      <h1>Agora status</h1>
      <p className="lead">Whether each part of Agora is working right now.</p>
      <StatusBoard />
    </PublicPage>
  );
}
