"use client";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "@/lib/api/http";
import { waitlist, type WaitlistStatus } from "@/lib/api/waitlist";
import { useLang } from "@/lib/i18n";
import { waitlistProblem, type WaitlistProblem } from "./problems";
import { WORDS, fill } from "./wording";

type Load = { kind: "loading" } | { kind: "error"; error: unknown } | { kind: "ready"; status: WaitlistStatus };
type Problem = WaitlistProblem;

/** The waitlist form with every state: loading, could not load (retry), closed, the form, sending, error, done. */
export function WaitlistForm() {
  const [lang] = useLang();
  const w = WORDS[lang];
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [email, setEmail] = useState("");
  const [field, setField] = useState("");
  const [other, setOther] = useState("");
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [done, setDone] = useState(false);
  const doneRef = useRef<HTMLHeadingElement>(null);
  const emailRef = useRef<HTMLInputElement>(null);
  const fieldRef = useRef<HTMLSelectElement>(null);
  const otherRef = useRef<HTMLInputElement>(null);
  const consentRef = useRef<HTMLInputElement>(null);

  const fetchStatus = useCallback(async () => {
    setLoad({ kind: "loading" });
    try {
      setLoad({ kind: "ready", status: await waitlist.status() });
    } catch (e) {
      setLoad({ kind: "error", error: e });
    }
  }, []);
  // eslint-disable-next-line react-hooks/set-state-in-effect -- loading the waitlist state is the effect's job
  useEffect(() => { void fetchStatus(); }, [fetchStatus]);
  useEffect(() => { if (done) doneRef.current?.focus(); }, [done]);

  function fail(p: Problem) {
    setProblem(p);
    const target = { email: emailRef, field: fieldRef, other: otherRef, consent: consentRef }[p.field ?? "email"];
    if (p.field) target.current?.focus();
  }

  async function submit(e: React.FormEvent, status: WaitlistStatus) {
    e.preventDefault();
    if (!email.trim()) return fail({ field: "email", message: w.needEmail });
    if (!field) return fail({ field: "field", message: w.needField });
    if (field === "other" && !other.trim()) return fail({ field: "other", message: w.needOther });
    if (!consent) return fail({ field: "consent", message: w.needConsent });
    setProblem(null);
    setBusy(true);
    try {
      await waitlist.join({ email: email.trim(), field, ...(field === "other" ? { field_other: other.trim() } : {}),
        consent: true, consent_version: status.consent.version, lang });
      setDone(true);
    } catch (err) {
      const code = err instanceof ApiError ? err.status : 0;
      if (code === 409 || code === 403) {
        setConsent(false);
        await fetchStatus();
        if (code === 409) fail(waitlistProblem(err, w, "join"));
      } else {
        fail(waitlistProblem(err, w, "join"));  // the visitor's language, never the server's English text
      }
    } finally {
      setBusy(false);
    }
  }

  if (load.kind === "loading") return <p className="muted" role="status">{w.loading}</p>;
  if (load.kind === "error") {
    const why = waitlistProblem(load.error, w, "load").message;
    return (
      <div className="stack">
        <p role="alert" className="alert alert-error">{w.loadError}{why !== w.loadError ? ` ${why}` : ""}</p>
        <div className="row"><button type="button" className="btn" onClick={() => void fetchStatus()}>{w.retry}</button></div>
      </div>
    );
  }
  const s = load.status;
  if (!s.open) {
    return (
      <div className="card stack" role="status">
        <h3>{w.closedTitle}</h3>
        <p className="muted">{w.closed}</p>
      </div>
    );
  }
  if (done) {
    return (
      <div className="card stack" role="status" aria-live="polite">
        <h3 ref={doneRef} tabIndex={-1}>{w.doneTitle}</h3>
        <p>{fill(w.done, { days: s.pending_days })}</p>
        <div className="row">
          <button type="button" className="btn" onClick={() => { setDone(false); setEmail(""); setConsent(false); }}>{w.again}</button>
        </div>
      </div>
    );
  }
  const err = (f: Problem["field"]) => problem?.field === f;
  const describedBy = (f: Problem["field"], hint?: string) => [hint, err(f) ? "wl-problem" : ""].filter(Boolean).join(" ") || undefined;
  return (
    <form className="card stack waitlist-form" onSubmit={(e) => void submit(e, s)} noValidate aria-label={w.formName}>
      <div className="field">
        <label htmlFor="wl-email">{w.email}</label>
        <input id="wl-email" ref={emailRef} type="email" value={email} onChange={(e) => setEmail(e.target.value)}
          autoComplete="email" inputMode="email" maxLength={254} required aria-invalid={err("email") || undefined}
          aria-describedby={describedBy("email", "wl-email-hint")} />
        <span id="wl-email-hint" className="hint">{w.emailHint}</span>
      </div>
      <div className="field">
        <label htmlFor="wl-field">{w.field}</label>
        <select id="wl-field" ref={fieldRef} value={field} onChange={(e) => setField(e.target.value)} required
          aria-invalid={err("field") || undefined} aria-describedby={describedBy("field")}>
          <option value="">{w.fieldChoose}</option>
          {s.fields.map((f) => <option key={f.key} value={f.key}>{f.label[lang]}</option>)}
        </select>
      </div>
      {field === "other" && (
        <div className="field">
          <label htmlFor="wl-other">{w.other}</label>
          <input id="wl-other" ref={otherRef} type="text" value={other} onChange={(e) => setOther(e.target.value)}
            maxLength={s.field_other_max} required aria-invalid={err("other") || undefined}
            aria-describedby={describedBy("other", "wl-other-hint")} />
          <span id="wl-other-hint" className="hint">{fill(w.otherHint, { n: s.field_other_max })}</span>
        </div>
      )}
      <fieldset className="field">
        <legend>{w.consentLegend}</legend>
        <label className="check" htmlFor="wl-consent">
          <input id="wl-consent" ref={consentRef} type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)}
            required aria-invalid={err("consent") || undefined} aria-describedby={describedBy("consent", "wl-consent-more")} />
          <span>{s.consent.text[lang]}</span>
        </label>
        <div id="wl-consent-more" className="hint small stack">
          {(s.sender.name || s.sender.address) && <span>{w.sentBy}: {[s.sender.name, s.sender.address].filter(Boolean).join(", ")}</span>}
          <span>{w.contact}: <ContactLink contact={s.sender.contact} pageLabel={w.contactPage} /></span>
          <span>{fill(w.privacyMore, { days: s.pending_days })}</span>
        </div>
      </fieldset>
      <p className="small"><Link href="/privacy#waitlist">{w.privacyLink}</Link></p>
      <div aria-live="assertive">
        {problem && <p id="wl-problem" role="alert" className="alert alert-error">{problem.message}</p>}
      </div>
      <div className="row">
        <button className="btn btn-primary btn-lg" type="submit" disabled={busy} aria-disabled={busy || undefined}>
          {busy ? w.sending : w.submit}
        </button>
      </div>
      <p className="sr-only" role="status">{busy ? w.sending : ""}</p>
    </form>
  );
}

function ContactLink({ contact, pageLabel }: { contact: string; pageLabel: string }) {
  if (/^[^@\s]+@[^@\s]+$/.test(contact)) return <a href={`mailto:${contact}`}>{contact}</a>;
  if (contact.startsWith("/")) return <Link href={contact}>{pageLabel}</Link>;
  if (/^https:\/\//.test(contact)) return <a href={contact} rel="noopener noreferrer">{contact}</a>;
  return <span>{contact}</span>;
}

