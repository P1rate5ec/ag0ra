"use client";
import { useState, type FormEvent } from "react";
import { groups as groupsApi } from "@/lib/api/groups";
import {
  MAX_QUESTIONS, QUESTION_LABELS, QUESTION_TYPES, money, surveys, type OwnedSurvey, type Question, type QuestionType, type SurveyInput,
} from "@/lib/api/surveys";
import { useApi } from "@/lib/useApi";
import { Glyph } from "@/components/Glyph";

type Draft = Partial<Question> & { key: number; optionsText?: string };
const lines = (s: string) => s.split("\n").map((x) => x.trim()).filter(Boolean);
const tags = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);
let seq = 0;
const blank = (type: QuestionType = "single"): Draft => ({ key: ++seq, type, text: "", required: true, optionsText: "", min: type === "scale" ? 1 : null, max: type === "scale" ? 5 : null });

/** Question editor for one row: the inputs depend on the type the API supports (service.validate_questions). */
function QuestionRow({ q, i, onChange, onRemove }: { q: Draft; i: number; onChange: (q: Draft) => void; onRemove: () => void }) {
  const id = `q${q.key}`;
  const opts = lines(q.optionsText ?? "");
  return (
    <fieldset className="card stack" aria-label={`Question ${i + 1}`}>
      <div className="spread">
        <strong>Question {i + 1}</strong>
        <button type="button" className="btn btn-sm btn-ghost" onClick={onRemove}>Remove</button>
      </div>
      <div className="row">
        <div className="field"><label htmlFor={`${id}-type`}>Type</label>
          <select id={`${id}-type`} value={q.type} onChange={(e) => onChange({ ...blank(e.target.value as QuestionType), key: q.key, text: q.text, optionsText: q.optionsText })}>
            {QUESTION_TYPES.map((t) => <option key={t} value={t}>{QUESTION_LABELS[t]}</option>)}
          </select>
        </div>
        {q.type !== "attention" && (
          <label className="check"><input type="checkbox" checked={q.required ?? true} onChange={(e) => onChange({ ...q, required: e.target.checked })} /> Required</label>
        )}
      </div>
      <div className="field"><label htmlFor={`${id}-text`}>Question text</label>
        <input id={`${id}-text`} type="text" maxLength={500} required value={q.text ?? ""} onChange={(e) => onChange({ ...q, text: e.target.value })} />
      </div>
      {(q.type === "single" || q.type === "multi" || q.type === "attention") && (
        <div className="field"><label htmlFor={`${id}-opts`}>Options (one per line, 2 to 12)</label>
          <textarea id={`${id}-opts`} rows={4} value={q.optionsText ?? ""} onChange={(e) => onChange({ ...q, optionsText: e.target.value })} />
        </div>
      )}
      {q.type === "attention" && (
        <div className="field"><label htmlFor={`${id}-exp`}>Correct answer (people who miss it are left out of results)</label>
          <select id={`${id}-exp`} value={q.expected ?? ""} onChange={(e) => onChange({ ...q, expected: e.target.value })} required>
            <option value="">Choose…</option>
            {opts.map((o) => <option key={o}>{o}</option>)}
          </select>
        </div>
      )}
      {(q.type === "scale" || q.type === "number") && (
        <div className="row">
          <div className="field"><label htmlFor={`${id}-min`}>Lowest{q.type === "scale" ? " (0 to 10)" : " (optional)"}</label>
            <input id={`${id}-min`} type="number" min={q.type === "scale" ? 0 : undefined} max={q.type === "scale" ? 10 : undefined} value={q.min ?? ""}
              onChange={(e) => onChange({ ...q, min: e.target.value === "" ? null : Number(e.target.value) })} /></div>
          <div className="field"><label htmlFor={`${id}-max`}>Highest{q.type === "scale" ? " (0 to 10)" : " (optional)"}</label>
            <input id={`${id}-max`} type="number" min={q.type === "scale" ? 0 : undefined} max={q.type === "scale" ? 10 : undefined} value={q.max ?? ""}
              onChange={(e) => onChange({ ...q, max: e.target.value === "" ? null : Number(e.target.value) })} /></div>
          {q.type === "scale" && (
            <div className="field"><label htmlFor={`${id}-labels`}>End labels (optional, comma separated)</label>
              <input id={`${id}-labels`} type="text" placeholder="Not at all, Very" value={(q.labels ?? []).join(", ")} onChange={(e) => onChange({ ...q, labels: tags(e.target.value) })} /></div>
          )}
        </div>
      )}
    </fieldset>
  );
}

/** Create a group poll (free) or an Agora-wide survey (paid, optionally sponsored and reviewed). Saves a draft. */
export function SurveyBuilder({ onCreated }: { onCreated: (s: OwnedSurvey) => void }) {
  const pricing = useApi(() => surveys.pricing(), []);
  const myGroups = useApi(() => groupsApi.mine(), []);
  const [audience, setAudience] = useState<"group" | "agora">("group");
  const [sponsored, setSponsored] = useState(false);
  const [approved, setApproved] = useState(false);
  const [qs, setQs] = useState<Draft[]>(() => [blank()]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const p = pricing.data;

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const s = (k: string) => String(fd.get(k) ?? "").trim();
    const input: SurveyInput = {
      audience, title: s("title"), description: s("description"),
      questions: qs.map(({ key: _k, optionsText, ...q }) => { void _k; return { ...q, options: lines(optionsText ?? "") }; }),
    };
    if (audience === "group") input.group_id = s("group_id");
    else {
      Object.assign(input, {
        group_id: s("pay_group") || null, consent_text: s("consent_text"), raw_export: fd.get("raw_export") === "on",
        retention_days: Number(s("retention_days") || 365), min_k: Number(s("min_k") || 10),
        targeting: { fields: tags(s("fields")), topics: tags(s("topics")) },
        ethics: { board: s("board"), protocol_id: s("protocol_id"), institution: s("institution"), contact: s("contact"), approved },
        sponsored, sponsor_name: s("sponsor_name"),
      });
    }
    setBusy(true);
    setErr(null);
    try {
      onCreated(await surveys.create(input));
    } catch (x) {
      setErr(x instanceof Error ? x.message : "Could not save the survey");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit} aria-label="New survey">
      {err && <p role="alert" className="alert alert-error">{err}</p>}
      <div className="card stack">
        <div className="field"><label htmlFor="sv-aud">Who answers</label>
          <select id="sv-aud" value={audience} onChange={(e) => setAudience(e.target.value as "group" | "agora")}>
            <option value="group">An anonymous poll in one of my groups (free)</option>
            <option value="agora">Agora members in a field ({p ? money(p.agora_survey.price_minor, p.currency) : "paid"}, up to {p?.agora_survey.max_responses ?? 300} answers, {p?.agora_survey.duration_days ?? 30} days)</option>
          </select>
        </div>
        {audience === "group" ? (
          <div className="field"><label htmlFor="sv-group">Group</label>
            <select id="sv-group" name="group_id" required>
              {(myGroups.data ?? []).map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
            </select>
            <span className="small muted">Members answer anonymously. You see totals only after the poll closes, and only if at least 3 people answered.</span>
          </div>
        ) : (
          <p className="small muted">Only members who opted in to surveys and whose fields or topics match see it. You never learn who they are: totals appear after at least the minimum number of answers, in batches of 5.</p>
        )}
        <div className="field"><label htmlFor="sv-title">Title</label><input id="sv-title" name="title" type="text" maxLength={200} required minLength={3} /></div>
        <div className="field"><label htmlFor="sv-desc">Description</label><textarea id="sv-desc" name="description" maxLength={5000} rows={3} /></div>
      </div>

      {qs.map((q, i) => (
        <QuestionRow key={q.key} q={q} i={i} onChange={(nq) => setQs(qs.map((x) => (x.key === q.key ? nq : x)))} onRemove={() => setQs(qs.filter((x) => x.key !== q.key))} />
      ))}
      <div className="row">
        <button type="button" className="btn btn-sm" disabled={qs.length >= MAX_QUESTIONS} onClick={() => setQs([...qs, blank()])}><Glyph k="question" size="sm" /> Add a question</button>
        <span className="small muted">{qs.length} of {MAX_QUESTIONS}</span>
      </div>

      {audience === "agora" && (
        <div className="card stack" aria-label="Research details">
          <h2>Consent and ethics</h2>
          <div className="field"><label htmlFor="sv-consent">Consent text (what it is for, who sees what, how to withdraw)</label>
            <textarea id="sv-consent" name="consent_text" rows={4} maxLength={10000} required minLength={30} /></div>
          <div className="row">
            <div className="field"><label htmlFor="sv-fields">Fields (comma separated)</label><input id="sv-fields" name="fields" type="text" placeholder="ecology, statistics" /></div>
            <div className="field"><label htmlFor="sv-topics">Topics (comma separated)</label><input id="sv-topics" name="topics" type="text" /></div>
          </div>
          <div className="row">
            <div className="field"><label htmlFor="sv-k">Minimum answers before you see totals (5 to 100)</label><input id="sv-k" name="min_k" type="number" min={5} max={100} defaultValue={10} /></div>
            <div className="field"><label htmlFor="sv-ret">Delete answers this many days after it closes</label><input id="sv-ret" name="retention_days" type="number" min={1} max={1095} defaultValue={365} /></div>
          </div>
          <label className="check"><input type="checkbox" name="raw_export" /> Let me download anonymous answer rows after it closes (respondents are told before answering)</label>
          <label className="check"><input type="checkbox" checked={approved} onChange={(e) => setApproved(e.target.checked)} /> An ethics board approved this study</label>
          {approved && (
            <div className="row">
              <div className="field"><label htmlFor="sv-board">Board</label><input id="sv-board" name="board" type="text" required /></div>
              <div className="field"><label htmlFor="sv-proto">Protocol id</label><input id="sv-proto" name="protocol_id" type="text" required /></div>
              <div className="field"><label htmlFor="sv-inst">Institution</label><input id="sv-inst" name="institution" type="text" /></div>
              <div className="field"><label htmlFor="sv-contact">Contact</label><input id="sv-contact" name="contact" type="text" /></div>
            </div>
          )}
          <div className="field"><label htmlFor="sv-pay">Pay from</label>
            <select id="sv-pay" name="pay_group" defaultValue="">
              <option value="">My wallet</option>
              {(myGroups.data ?? []).filter((g) => g.my_role === "admin").map((g) => <option key={g.id} value={g.id}>{g.name} (group wallet)</option>)}
            </select>
          </div>
          <label className="check"><input type="checkbox" checked={sponsored} onChange={(e) => setSponsored(e.target.checked)} /> This is sponsored (an ad)</label>
          {sponsored && (
            <>
              <div className="field"><label htmlFor="sv-sponsor">Sponsor name (shown to everyone)</label><input id="sv-sponsor" name="sponsor_name" type="text" maxLength={200} required minLength={2} /></div>
              <p className="small muted">Sponsored surveys are labelled &ldquo;Sponsored&rdquo; and reviewed by Agora before they go live. Agora refuses an ad only for direct incitement to violence or illegal content, and refunds it if refused.</p>
            </>
          )}
        </div>
      )}
      <div><button className="btn btn-primary" disabled={busy || !qs.length}>{busy ? "Saving…" : "Save draft"}</button></div>
    </form>
  );
}
