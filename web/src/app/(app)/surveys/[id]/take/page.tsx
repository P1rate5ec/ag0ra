"use client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { surveys } from "@/lib/api/surveys";
import { useApi } from "@/lib/useApi";
import { PageHeader } from "@/components/ui";
import { PreviewTag } from "@/components/FeatureScreen";
import { TakeSurvey } from "@/components/surveys/TakeSurvey";

export default function TakeSurveyPage() {
  const { id } = useParams<{ id: string }>();
  const s = useApi(() => surveys.take(id), [id]);
  return (
    <>
      <div className="spread" style={{ marginBottom: 16 }}><Link href="/surveys">← Surveys</Link><PreviewTag /></div>
      {s.error ? <p role="alert" className="alert alert-error">{s.error}</p>
        : s.loading || !s.data ? <p className="muted">Loading…</p>
        : (
          <>
            <PageHeader title={s.data.title} subtitle={`${s.data.sponsored ? "Sponsored by" : "By"} ${s.data.by}${s.data.description ? ` · ${s.data.description}` : ""}`}
              actions={s.data.label ? <span className="tag tag-accent">{s.data.label}</span> : undefined} />
            <TakeSurvey survey={s.data} />
          </>
        )}
    </>
  );
}
