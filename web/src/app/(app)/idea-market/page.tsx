"use client";
import { PageHeader } from "@/components/ui";
import { PreviewTag } from "@/components/FeatureScreen";
import { IdeaBrowse } from "@/components/wave3/IdeaMarket";

export default function IdeaMarketPage() {
  return (
    <>
      <PageHeader title="Idea Market" subtitle="Post an idea, find builders. Only the teaser is public." actions={<PreviewTag />} />
      <IdeaBrowse />
    </>
  );
}
