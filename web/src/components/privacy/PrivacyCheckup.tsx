"use client";
// Privacy checkup: a five-step guided walk through the settings that decide who sees and finds you.
// API: lib/api/privacy.ts (services/agora/modules/account/privacy_routes.py).
import { useState, type ReactNode } from "react";
import { privacy, type PrivacyPrefs } from "@/lib/api/privacy";
import { useApi } from "@/lib/useApi";
import { Async } from "@/components/ui";
import { Glyph } from "@/components/Glyph";

const STEPS = ["Your profile", "How people find you", "Your activity", "AI and your content", "Security"] as const;

export function PrivacyCheckup() {
  const state = useApi(() => privacy.get());
  return (
    <section id="privacy-checkup" className="card stack" aria-labelledby="checkup-h">
      <h2 id="checkup-h" className="gh"><Glyph k="protect" />Privacy checkup</h2>
      <Async state={state}>{(p) => <Steps initial={p} />}</Async>
    </section>
  );
}

function Toggle({ id, checked, onChange, children, hint }: {
  id: string; checked: boolean; onChange: (v: boolean) => void; children: ReactNode; hint: string;
}) {
  return (
    <div className="stack" style={{ gap: 2 }}>
      <label className="check" htmlFor={id}><input id={id} type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
        <span>{children}</span></label>
      <span className="small muted">{hint}</span>
    </div>
  );
}

function Steps({ initial }: { initial: PrivacyPrefs }) {
  const [step, setStep] = useState(0);
  const [prefs, setPrefs] = useState(initial);
  const [msg, setMsg] = useState<string | null>(null);
  const save = async (patch: Partial<PrivacyPrefs>) => {
    setPrefs({ ...prefs, ...patch });
    try {
      const out = await privacy.set(patch);
      setPrefs({ discoverable_by_email: out.discoverable_by_email, search_engine_indexing: out.search_engine_indexing,
        show_online_status: out.show_online_status, read_receipts: out.read_receipts });
      setMsg("Saved.");
    } catch (e) {
      setPrefs(prefs);
      setMsg(e instanceof Error ? e.message : "Could not save. Please try again.");
    }
  };
  const last = step === STEPS.length - 1;
  return (
    <div className="stack">
      <p className="small muted" aria-live="polite">Step {step + 1} of {STEPS.length}: {STEPS[step]}</p>
      <ol className="row" aria-label="Checkup steps" style={{ listStyle: "none", padding: 0, margin: 0 }}>
        {STEPS.map((s, i) => (
          <li key={s}><button type="button" className={`btn btn-sm${i === step ? " btn-primary" : " btn-ghost"}`}
            aria-current={i === step ? "step" : undefined} onClick={() => { setStep(i); setMsg(null); }}>{i + 1}. {s}</button></li>
        ))}
      </ol>
      <div className="stack" role="group" aria-label={STEPS[step]}>
        {step === 0 && (
          <>
            <h3 style={{ margin: 0 }}>Who sees your profile fields</h3>
            <p className="small">Each field of your profile (bio, fields, topics, goals and more) can be public, for followers, for your matches only, or just for you.</p>
            <p><a href="#privacy">Review who sees each field</a></p>
          </>
        )}
        {step === 1 && (
          <>
            <h3 style={{ margin: 0 }}>How people can find you</h3>
            <Toggle id="pc-email" checked={prefs.discoverable_by_email} onChange={(v) => save({ discoverable_by_email: v })}
              hint="Off: someone who knows your e-mail address cannot use it to find your profile.">
              Let people who know my e-mail address find me</Toggle>
            <Toggle id="pc-index" checked={prefs.search_engine_indexing} onChange={(v) => save({ search_engine_indexing: v })}
              hint="Off: search engines are asked not to list your public profile.">
              Let search engines show my public profile</Toggle>
          </>
        )}
        {step === 2 && (
          <>
            <h3 style={{ margin: 0 }}>Your activity</h3>
            <Toggle id="pc-online" checked={prefs.show_online_status} onChange={(v) => save({ show_online_status: v })}
              hint="Off: others do not see when you are active in chat.">
              Show when I am online</Toggle>
            <Toggle id="pc-receipts" checked={prefs.read_receipts} onChange={(v) => save({ read_receipts: v })}
              hint="Off: others do not see when you have read their messages, and you do not see theirs.">
              Send read receipts</Toggle>
          </>
        )}
        {step === 3 && (
          <>
            <h3 style={{ margin: 0 }}>AI and your content</h3>
            <p className="small">AI is off by default for your private content, and Agora never trains AI on it. You decide what AI features and agents may read.</p>
            <p><a href="#ai">Review AI settings</a></p>
          </>
        )}
        {step === 4 && (
          <>
            <h3 style={{ margin: 0 }}>Keep your account safe</h3>
            <p className="small">Check your sign-in methods, two-step sign-in, recovery codes and the devices signed in to your account.</p>
            <p><a href="#security">Review security</a></p>
          </>
        )}
      </div>
      <p role="status" className="small muted" style={{ margin: 0 }}>{msg}</p>
      <div className="row">
        <button type="button" className="btn btn-sm" disabled={step === 0} onClick={() => { setStep(step - 1); setMsg(null); }}>Back</button>
        <button type="button" className="btn btn-sm btn-primary" onClick={() => { setStep(last ? 0 : step + 1); setMsg(last ? "Checkup done. You can run it again any time." : null); }}>
          {last ? "Finish" : "Next"}</button>
      </div>
    </div>
  );
}
