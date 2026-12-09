"use client";
import type { ReactNode } from "react";
import { useFeatures } from "@/lib/useFeatures";
import { isEnabled } from "@/lib/release";

/** Renders `children` only when GET /v1/features lists `module` for this member (third-pass N3: a core screen must
 * not show a widget of a feature that is switched off; its API answers 404). Nothing while the list loads. */
export function WhenEnabled({ module, children, fallback = null }: { module: string; children: ReactNode; fallback?: ReactNode }) {
  const f = useFeatures();
  return <>{isEnabled(f.data, module) ? children : fallback}</>;
}
