"use client";
/** Short onboarding (Kimi V1 plan phase 2 item 9; ui-redesign §8): three parts instead of ten steps. Each part is
 * saved on the server when the member moves on, so a reload, closing the tab or signing out and back in resumes at
 * the first part not saved yet. "I'll finish this later" keeps what is saved and lets the member into the app. The
 * last part previews what other people see and offers an optional, verified-only works import. */
import { useEffect, useState } from "react";
import { FeedLinkCard } from "./FeedLink";
import { CHAPTERS, profile, type Chapter, type Profile, type ProfileField, type ProfileIn } from "@/lib/api/profile";
import type { Visibility } from "@/lib/api/types";
import { ListInput } from "./ListInput";
import { VisibilitySelect } from "./VisibilitySelect";
import { VerifiedImportCard, VisibilityPreview } from "./OnboardingParts";
import { UnverifiedImportCard } from "./UnverifiedImport";
import { invalidate } from "@/lib/queryCache";
import { useT, type MessageKey } from "@/lib/i18n";

const CAREER = ["undergrad", "masters", "phd", "postdoc", "faculty", "industry", "independent", "other"];
const GOALS = ["collaborator", "co-author", "mentor", "mentee", "study group"];
const VIS_FIELDS: ProfileField[] = ["bio", "fields", "methods", "topics", "career_stage", "goals", "open_questions", "availability"];

interface Draft {
  display_name: string; bio: string; fields: string[]; methods: string[]; topics: string[]; career_stage: string;
  goals: string[]; open_questions: string[]; availability: string; visibility: Partial<Record<ProfileField, Visibility>>;
}

function draftFrom(p: Profile): Draft {
  return {
    display_name: p.display_name ?? "", bio: p.bio ?? "", fields: p.fields, methods: p.methods, topics: p.topics,
    career_stage: p.career_stage ?? "", goals: p.goals, open_questions: p.open_questions, availability: p.availability ?? "",
    visibility: Object.fromEntries(VIS_FIELDS.map((f) => [f, p.visibility?.[f] ?? (f === "open_questions" || f === "availability" ? "matches" : "public")])),
  };
}

function payload(chapter: Chapter, d: Draft): ProfileIn {
  if (chapter === "you") {
    return { ...(d.display_name.trim() ? { display_name: d.display_name.trim() } : {}), bio: d.bio, fields: d.fields,
      methods: d.methods, topics: d.topics, ...(d.career_stage ? { career_stage: d.career_stage } : {}) };
  }
  if (chapter === "intent") return { goals: d.goals, open_questions: d.open_questions, availability: d.availability };
  return { visibility: d.visibility };
}

export function Onboarding({ onDone, onLater }: { onDone: () => void; onLater?: () => void }) {
  const t = useT();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [chapter, setChapter] = useState<Chapter>("you");
  const [saved, setSaved] = useState<Set<Chapter>>(new Set());
  const [resumed, setResumed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const i = CHAPTERS.indexOf(chapter);
  const last = i === CHAPTERS.length - 1;
  const set = (patch: Partial<Draft>) => setDraft((d) => (d ? { ...d, ...patch } : d));

  useEffect(() => {  // start from what the server has: the sign-in name, and any part saved before a reload
    const ctrl = new AbortController();
    profile.me().then((p) => {
      if (ctrl.signal.aborted) return;
      setDraft(draftFrom(p));
      const ob = (p as Profile & { onboarding?: { chapters?: { chapter: Chapter; saved: boolean }[]; resume_chapter?: Chapter | null } }).onboarding;
      const done = new Set((ob?.chapters ?? []).filter((c) => c.saved).map((c) => c.chapter));
      setSaved(done);
      if (done.size > 0) {
        setResumed(true);
        setChapter(ob?.resume_chapter ?? "connect");
      }
    }).catch((e: unknown) => {
      if (!ctrl.signal.aborted) {
        setError(e instanceof Error ? e.message : t("ob.saveFailed"));
        setDraft(draftFrom({ visibility: {}, fields: [], methods: [], topics: [], goals: [], open_questions: [] } as unknown as Profile));
      }
    });
    return () => ctrl.abort();
  }, [t]);

  async function save(): Promise<boolean> {
    if (!draft) return false;
    setBusy(true);
    setError(null);
    try {
      await profile.saveChapter(chapter, payload(chapter, draft));
      setSaved((s) => new Set([...s, chapter]));
      invalidate(["profile"], ["account"]);
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : t("ob.saveFailed"));
      return false;
    } finally {
      setBusy(false);
    }
  }

  /** Moving to another part saves this one first, so the preview and a resume never miss what was typed. */
  async function go(to: Chapter) {
    if (to !== chapter && (await save())) setChapter(to);
  }

  async function next() {
    if (!(await save())) return;
    if (!last) {
      setChapter(CHAPTERS[i + 1]!);
      return;
    }
    try {
      await profile.finish();
      onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : t("ob.saveFailed"));
    }
  }

  async function later() {
    if (!(await save())) return;
    try {
      await profile.later();
      (onLater ?? onDone)();
    } catch (e) {
      setError(e instanceof Error ? e.message : t("ob.saveFailed"));
    }
  }

  const progress = Math.round(((i + 1) / CHAPTERS.length) * 100);
  return (
    <form className="card narrow stack" onSubmit={(e) => { e.preventDefault(); void next(); }} aria-labelledby="ob-title">
      {resumed && <p role="status" className="alert">{t("ob.resumed")}</p>}
      <nav aria-label={t("ob.chapters")}>
        <ol className="ob-chapters row" style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {CHAPTERS.map((c, k) => (
            <li key={c}>
              <button type="button" className={c === chapter ? "btn btn-sm btn-primary" : "btn btn-sm btn-ghost"}
                aria-current={c === chapter ? "step" : undefined} disabled={busy || !draft} onClick={() => void go(c)}>
                {k + 1}.<span className="ob-ch-name"> {t(`ob.ch.${c}` as MessageKey)}</span>{saved.has(c) ? <span className="small"> ✓<span className="sr-only"> {t("ob.savedMark")}</span></span> : null}
              </button>
            </li>
          ))}
        </ol>
      </nav>
      <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress}
        aria-label={t("ob.chapterOf", { i: i + 1, n: CHAPTERS.length })}>
        <div style={{ width: `${progress}%` }} />
      </div>
      <p className="small muted">{t("ob.chapterOf", { i: i + 1, n: CHAPTERS.length })}</p>
      <h1 id="ob-title">{t(`ob.ch.${chapter}` as MessageKey)}</h1>
      {!draft ? <p className="muted" aria-live="polite">…</p> : (
        <>
          {chapter === "you" && (
            <>
              <p className="small muted">{t("ob.minHint")}</p>
              <div className="field">
                <label htmlFor="ob-name">{t("ob.displayName")}</label>
                <input id="ob-name" type="text" maxLength={200} value={draft.display_name} onChange={(e) => set({ display_name: e.target.value })} />
              </div>
              <div className="field">
                <label htmlFor="ob-bio">{t("ob.bio")}</label>
                <textarea id="ob-bio" maxLength={3000} value={draft.bio} onChange={(e) => set({ bio: e.target.value })} />
              </div>
              <ListInput id="fields" label={t("field.fields")} hint={t("ob.fieldsHint")} value={draft.fields} onChange={(v) => set({ fields: v })} />
              <ListInput id="methods" label={t("field.methods")} hint={t("ob.methodsHint")} value={draft.methods} onChange={(v) => set({ methods: v })} />
              <ListInput id="topics" label={t("field.topics")} value={draft.topics} onChange={(v) => set({ topics: v })} />
              <div className="field">
                <label htmlFor="career">{t("field.career_stage")}</label>
                <select id="career" value={draft.career_stage} onChange={(e) => set({ career_stage: e.target.value })}>
                  <option value="">{t("ob.choose")}</option>
                  {CAREER.map((c) => <option key={c} value={c}>{t(`ob.career.${c}` as MessageKey)}</option>)}
                </select>
              </div>
            </>
          )}
          {chapter === "intent" && (
            <>
              <fieldset className="stack">
                <legend>{t("ob.lookingFor")}</legend>
                {GOALS.map((g) => (
                  <label key={g} className="check">
                    <input type="checkbox" checked={draft.goals.includes(g)}
                      onChange={(e) => set({ goals: e.target.checked ? [...draft.goals, g] : draft.goals.filter((x) => x !== g) })} />
                    <span>{t(`ob.goal.${g}` as MessageKey)}</span>
                  </label>
                ))}
              </fieldset>
              <ListInput id="questions" label={t("ob.questions")} max={10} hint={t("ob.questionsHint")} value={draft.open_questions} onChange={(v) => set({ open_questions: v })} />
              <div className="field">
                <label htmlFor="availability">{t("ob.availability")}</label>
                <textarea id="availability" maxLength={500} value={draft.availability} onChange={(e) => set({ availability: e.target.value })} />
              </div>
            </>
          )}
          {chapter === "connect" && (
            <>
              <fieldset className="stack">
                <legend>{t("ob.title.visibility")}</legend>
                <p className="small muted">{t("ob.visIntro")}</p>
                {VIS_FIELDS.map((f) => (
                  <VisibilitySelect key={f} id={`vis-${f}`} label={t(`field.${f}` as MessageKey)}
                    value={(draft.visibility[f] ?? "public") as Visibility}
                    onChange={(v) => set({ visibility: { ...draft.visibility, [f]: v } })} />
                ))}
              </fieldset>
              <VisibilityPreview visibility={draft.visibility} />
              <VerifiedImportCard />
              <UnverifiedImportCard />
              <FeedLinkCard />
            </>
          )}
        </>
      )}

      {error && <p role="alert" className="alert alert-error">{error}</p>}
      <div className="spread ob-actions">
        <button type="button" className="btn btn-ghost" disabled={i === 0 || busy} onClick={() => void go(CHAPTERS[i - 1]!)}>{t("ob.back")}</button>
        <div className="row">
          <button type="button" className="btn" disabled={busy || !draft} onClick={() => void later()}>{t("ob.later")}</button>
          <button type="submit" className="btn btn-primary" disabled={busy || !draft}>{last ? t("ob.finish") : t("ob.saveContinue")}</button>
        </div>
      </div>
    </form>
  );
}
