"use client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { surveys } from "@/lib/api/surveys";
import { useApi } from "@/lib/useApi";
import { PreviewTag } from "@/components/FeatureScreen";
import { SurveyManage } from "@/components/surveys/SurveyManage";

export default function SurveyOwnerPage() {
  const { id } = useParams<{ id: string }>();
  const s = useApi(() => surveys.get(id), [id]);
  return (
    <>
      <div className="spread" style={{ marginBottom: 16 }}><Link href="/surveys">← Surveys</Link><PreviewTag /></div>
      {s.error ? <p role="alert" className="alert alert-error">{s.error}</p>
        : s.loading || !s.data ? <p className="muted">Loading…</p>
        : <SurveyManage survey={s.data} onChange={s.setData} />}
    </>
  );
}
