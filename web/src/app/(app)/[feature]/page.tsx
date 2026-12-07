import { notFound } from "next/navigation";
import { FEATURES, featureBySlug } from "@/lib/features";
import { FeatureClient } from "./FeatureClient";

/** Registry-driven feature screens (src/lib/features.ts). Features with a dedicated page have their own folder. */
export const dynamicParams = false;

export function generateStaticParams() {
  return FEATURES.filter((f) => !f.custom).map((f) => ({ feature: f.slug }));
}

export default async function FeaturePage({ params }: { params: Promise<{ feature: string }> }) {
  const { feature } = await params;
  const f = featureBySlug(feature);
  if (!f || f.custom) notFound();
  return <FeatureClient slug={f.slug} />;
}
