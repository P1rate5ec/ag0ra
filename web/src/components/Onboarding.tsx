"use client";
import { useEffect, useState } from "react";
import { FeedLinkCard } from "./FeedLink";
import { profile, ONBOARDING_STEPS, type OnboardingStep, type ProfileField, type ProfileIn } from "@/lib/api/profile";
import { integrations, type ImportConsent } from "@/lib/api/integrations";
import { account } from "@/lib/api/account";

const ORCID_RE = /^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$/;
import type { Visibility } from "@/lib/api/types";
import { ListInput } from "./ListInput";
import { VisibilitySelect } from "./VisibilitySelect";
import { BlindSpotCard } from "./Wave2Cards";
import { useT, type MessageKey } from "@/lib/i18n";

const title = (step: OnboardingStep) => `ob.title.${step}` as MessageKey;
const CAREER = ["undergrad", "masters", "phd", "postdoc", "faculty", "industry", "independent", "other"];
const GOALS = ["collaborator", "co-author", "mentor", "mentee", "study group"];
const VIS_FIELDS: ProfileField[] = ["bio", "fields", "methods", "topics", "career_stage", "goals", "open_questions", "availability"];

export function Onboarding({ onDone }: { onDone: () => void }) {
  const t = useT();
  const [i, setI] = useState(0);
  const step = ONBOARDING_STEPS[i]!;
  const [data, setData] = useState<Required<Pick<ProfileIn, "fields" | "methods" | "topics" | "goals" | "open_questions">> & ProfileIn>({
    display_name: "", bio: "",
    fields: [], methods: [], topics: [], goals: [], open_questions: [], career_stage: null, availability: "",
    visibility: Object.fromEntries(VIS_FIELDS.map((f) => [f, f === "open_questions" || f === "availability" ? "matches" : "public"])),
  });
  const [consent, setConsent] = useState<ImportConsent>({ orcid: false, openalex: false, orcid_id: "" });
  const [hasOrcid, setHasOrcid] = useState(false);  // signed in with ORCID: the iD is already on the account
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const set = (patch: ProfileIn) => setData((d) => ({ ...d, ...patch }));
  useEffect(() => {  // start from the name the member already has (sign-in name or an earlier attempt)
    let live = true;
    profile.me().then((p) => {
      if (live && p.display_name) setData((d) => (d.display_name ? d : { ...d, display_name: p.display_name, bio: d.bio || p.bio || "" }));
    }).catch(() => undefined);
    account.me().then((a) => { if (live) setHasOrcid(Boolean(a.orcid)); }).catch(() => undefined);
    return () => { live = false; };
  }, []);

  function payload(): ProfileIn {
    if (step === "visibility") return { visibility: data.visibility };
    if (step === "basics") return { ...(data.display_name?.trim() ? { display_name: data.display_name.trim() } : {}), bio: data.bio };
    if (step === "import") return {};
    return { [step]: data[step as keyof ProfileIn] } as ProfileIn;
  }

  async function next(skip = false) {
    setBusy(true);
    setError(null);
    try {
      if (step === "import" && !skip) {
        const id = consent.orcid_id?.trim() ?? "";
        if ((consent.orcid || consent.openalex) && !hasOrcid && !ORCID_RE.test(id)) {
          setError(t("ob.orcidError"));
          return;
        }
        await integrations.setConsent({ ...consent, orcid_id: id || undefined });
        if (consent.orcid || consent.openalex) await integrations.runImport(consent);
      }
      await profile.onboardingStep(step, skip ? {} : payload(), skip);
      if (i === ONBOARDING_STEPS.length - 1) {
        await profile.finishOnboarding();
        onDone();
      }
      else setI(i + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("ob.saveFailed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card narrow stack" onSubmit={(e) => { e.preventDefault(); void next(); }} aria-labelledby="ob-title">
      <div className="progress" role="progressbar" aria-valuemin={1} aria-valuemax={ONBOARDING_STEPS.length} aria-valuenow={i + 1}
        aria-label={t("ob.step", { i: i + 1, n: ONBOARDING_STEPS.length })}>
        <div style={{ width: `${((i + 1) / ONBOARDING_STEPS.length) * 100}%` }} />
      </div>
      <p className="small muted">{t("ob.step", { i: i + 1, n: ONBOARDING_STEPS.length })}</p>
      <h1 id="ob-title">{t(title(step))}</h1>
      {i === ONBOARDING_STEPS.length - 1 && <BlindSpotCard />}

      {step === "basics" && (
        <>
          <div className="field">
            <label htmlFor="ob-name">{t("ob.displayName")}</label>
            <input id="ob-name" type="text" maxLength={200} value={data.display_name ?? ""} onChange={(e) => set({ display_name: e.target.value })} />
          </div>
          <div className="field">
            <label htmlFor="ob-bio">{t("ob.bio")}</label>
            <textarea id="ob-bio" maxLength={3000} value={data.bio ?? ""} onChange={(e) => set({ bio: e.target.value })} />
          </div>
        </>
      )}
      {step === "fields" && <ListInput id="fields" label={t("field.fields")} hint={t("ob.fieldsHint")} value={data.fields} onChange={(v) => set({ fields: v })} />}
      {step === "methods" && <ListInput id="methods" label={t("field.methods")} hint={t("ob.methodsHint")} value={data.methods} onChange={(v) => set({ methods: v })} />}
      {step === "topics" && <ListInput id="topics" label={t("field.topics")} value={data.topics} onChange={(v) => set({ topics: v })} />}
      {step === "career_stage" && (
        <div className="field">
          <label htmlFor="career">{t("field.career_stage")}</label>
          <select id="career" value={data.career_stage ?? ""} onChange={(e) => set({ career_stage: e.target.value || null })}>
            <option value="">{t("ob.choose")}</option>
            {CAREER.map((c) => <option key={c} value={c}>{t(`ob.career.${c}` as MessageKey)}</option>)}
          </select>
        </div>
      )}
      {step === "goals" && (
        <fieldset className="stack">
          <legend>{t("ob.lookingFor")}</legend>
          {GOALS.map((g) => (
            <label key={g} className="check">
              <input type="checkbox" checked={data.goals.includes(g)}
                onChange={(e) => set({ goals: e.target.checked ? [...data.goals, g] : data.goals.filter((x) => x !== g) })} />
              <span>{t(`ob.goal.${g}` as MessageKey)}</span>
            </label>
          ))}
        </fieldset>
      )}
      {step === "open_questions" && <ListInput id="questions" label={t("ob.questions")} max={10} hint={t("ob.questionsHint")} value={data.open_questions} onChange={(v) => set({ open_questions: v })} />}
      {step === "availability" && (
        <div className="field">
          <label htmlFor="availability">{t("ob.availability")}</label>
          <textarea id="availability" maxLength={500} value={data.availability ?? ""} onChange={(e) => set({ availability: e.target.value })} />
        </div>
      )}
      {step === "visibility" && (
        <div className="stack">
          <p className="muted">{t("ob.visIntro")}</p>
          {VIS_FIELDS.map((f) => (
            <VisibilitySelect key={f} id={`vis-${f}`} label={t(`field.${f}` as MessageKey)}
              value={(data.visibility?.[f] ?? "public") as Visibility}
              onChange={(v) => set({ visibility: { ...data.visibility, [f]: v } })} />
          ))}
        </div>
      )}
      {step === "import" && (
        <fieldset className="stack">
          <legend>{t("ob.importLegend")}</legend>
          <p className="small muted">{t("ob.importNote")}</p>
          <label className="check"><input type="checkbox" checked={consent.orcid} onChange={(e) => setConsent({ ...consent, orcid: e.target.checked })} />
            <span>{t("ob.importOrcid")}</span></label>
          <label className="check"><input type="checkbox" checked={consent.openalex} onChange={(e) => setConsent({ ...consent, openalex: e.target.checked })} />
            <span>{t("ob.importOpenalex")}</span></label>
          {(consent.orcid || consent.openalex) && (
            <div className="field">
              <label htmlFor="ob-orcid">{t("ob.orcidLabel")}{hasOrcid ? t("ob.orcidOptional") : ""}</label>
              <input id="ob-orcid" inputMode="text" autoComplete="off" placeholder="0000-0000-0000-0000"
                value={consent.orcid_id ?? ""} onChange={(e) => setConsent({ ...consent, orcid_id: e.target.value })} />
              <p className="small muted">{t("ob.orcidNote")}</p>
            </div>
          )}
        </fieldset>
      )}

      {step === "import" && <FeedLinkCard />}

      {error && <p role="alert" className="alert alert-error">{error}</p>}
      <div className="spread">
        <button type="button" className="btn btn-ghost" disabled={i === 0 || busy} onClick={() => setI(i - 1)}>{t("ob.back")}</button>
        <div className="row">
          <button type="button" className="btn" disabled={busy} onClick={() => void next(true)}>{t("ob.skip")}</button>
          <button type="submit" className="btn btn-primary" disabled={busy}>{i === ONBOARDING_STEPS.length - 1 ? t("ob.finish") : t("ob.next")}</button>
        </div>
      </div>
    </form>
  );
}
