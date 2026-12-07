"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { account } from "@/lib/api";
import { useApi } from "@/lib/useApi";
import { PageHeader } from "@/components/ui";
import { PreviewTag } from "@/components/FeatureScreen";
import { SurveyBuilder } from "@/components/surveys/SurveyBuilder";
import { AnswerTab, MySurveys, ReviewQueue } from "@/components/surveys/SurveyLists";

type Tab = "answer" | "mine" | "new" | "review";

export default function SurveysPage() {
  const router = useRouter();
  const me = useApi(() => account.me(), []);
  const isStaff = me.data?.roles.some((r) => r === "moderator" || r === "admin") ?? false;
  const [tab, setTab] = useState<Tab>("answer");
  const tabs: [Tab, string][] = [["answer", "Answer"], ["mine", "My surveys"], ["new", "New survey"], ...(isStaff ? [["review", "Ad review"] as [Tab, string]] : [])];
  return (
    <>
      <PageHeader title="Surveys & polls" subtitle="Anonymous polls in your groups, and research surveys to members in a field. Answering is always free." actions={<PreviewTag />} />
      <div className="tabs" role="tablist" style={{ marginBottom: 16 }}>
        {tabs.map(([k, label]) => <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{label}</button>)}
      </div>
      {tab === "answer" && <AnswerTab />}
      {tab === "mine" && <MySurveys />}
      {tab === "new" && <SurveyBuilder onCreated={(s) => router.push(`/surveys/${encodeURIComponent(s.id)}`)} />}
      {tab === "review" && isStaff && <ReviewQueue />}
    </>
  );
}
