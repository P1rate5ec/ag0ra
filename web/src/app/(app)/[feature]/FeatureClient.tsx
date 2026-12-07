"use client";
import { featureBySlug } from "@/lib/features";
import { FeatureScreen } from "@/components/FeatureScreen";

export function FeatureClient({ slug }: { slug: string }) {
  const f = featureBySlug(slug);
  return f ? <FeatureScreen feature={f} /> : null;
}
