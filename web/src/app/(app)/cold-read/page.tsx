"use client";
import { featureBySlug } from "@/lib/features";
import { FeatureScreen } from "@/components/FeatureScreen";
import { ColdReadInvitations } from "@/components/ColdRead";

export default function ColdReadPage() {
  return (
    <>
      <FeatureScreen feature={featureBySlug("cold-read")!} />
      <div style={{ marginTop: 12 }}><ColdReadInvitations /></div>
    </>
  );
}
