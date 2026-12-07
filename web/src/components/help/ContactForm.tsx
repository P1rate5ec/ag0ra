"use client";
import Link from "next/link";
import { useState } from "react";
import { useAuth } from "@/lib/auth/AuthProvider";
import {
  CATEGORY_LABELS, PRIVACY_KINDS, PRIVACY_KIND_LABELS, SUPPORT_CATEGORIES, support,
  type PrivacyKind, type SupportCategory,
} from "@/lib/api/support";

/** Contact support. Signed in: any topic. Signed out: only "can't get into my account", with a reply email. */
export function ContactForm() {
  const { session, ready } = useAuth();
  const signedIn = !!session;
  const [category, setCategory] = useState<SupportCategory | "">("");
  const [privacyKind, setPrivacyKind] = useState<PrivacyKind | "">("");
  const [email, setEmail] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (signedIn && !category) return setError("Pick a topic.");
    if (signedIn && category === "privacy" && !privacyKind) return setError("Pick the kind of privacy request.");
    setBusy(true);
    try {
      if (signedIn) {
        await support.create({ category: category as SupportCategory, subject, body, ...(category === "privacy" ? { privacy_kind: privacyKind as PrivacyKind } : {}) });
        setDone("Thanks. We've got your message and will reply here and in your notifications. You can follow it under Settings.");
      } else {
        await support.contactSignedOut({ email, subject, body });
        setDone("Thanks. We've got your message and will reply by email.");
      }
      setSubject(""); setBody("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not send. Try again.");
    } finally {
      setBusy(false);
    }
  }

  if (!ready) return <p className="muted" aria-live="polite">Loading…</p>;
  if (done) return <p role="status" className="alert">{done} <Link href="/help">Back to help</Link></p>;

  return (
    <form className="card stack" onSubmit={submit} aria-label="Contact support">
      {!signedIn && (
        <p className="small">
          You’re signed out, so we can only help with getting into your account here. For anything else,{" "}
          <Link href="/signin">sign in</Link> first.
        </p>
      )}
      {signedIn ? (
        <div className="field">
          <label htmlFor="ct-cat">Topic</label>
          <select id="ct-cat" value={category} onChange={(e) => setCategory(e.target.value as SupportCategory)} required>
            <option value="">Choose a topic</option>
            {SUPPORT_CATEGORIES.map((c) => <option key={c} value={c}>{CATEGORY_LABELS[c]}</option>)}
          </select>
          {category === "safety" && (
            <span className="hint">To report a specific person or post, use the report button next to it. If you’re in danger, contact local emergency services.</span>
          )}
        </div>
      ) : (
        <div className="field">
          <label htmlFor="ct-email">Email we can reply to</label>
          <input id="ct-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="email" maxLength={254} />
          <span className="hint">Used only to answer this message.</span>
        </div>
      )}
      {signedIn && category === "privacy" && (
        <fieldset className="field">
          <legend>What would you like?</legend>
          {PRIVACY_KINDS.map((k) => (
            <label key={k} className="check">
              <input type="radio" name="ct-privacy" value={k} checked={privacyKind === k} onChange={() => setPrivacyKind(k)} />
              {PRIVACY_KIND_LABELS[k]}
            </label>
          ))}
          <span className="hint">We answer privacy requests within 30 days. You can also download your data yourself from Settings.</span>
        </fieldset>
      )}
      <div className="field">
        <label htmlFor="ct-subject">Subject</label>
        <input id="ct-subject" type="text" value={subject} onChange={(e) => setSubject(e.target.value)} required minLength={3} maxLength={200}
          placeholder={signedIn ? "" : "For example: I lost my phone and can't sign in"} />
      </div>
      <div className="field">
        <label htmlFor="ct-body">What happened?</label>
        <textarea id="ct-body" rows={6} value={body} onChange={(e) => setBody(e.target.value)} required minLength={10} maxLength={5000} />
        <span className="hint">Please don’t include passwords or recovery codes. We will never ask for them.</span>
      </div>
      {error && <p role="alert" className="alert alert-error">{error}</p>}
      <div className="row"><button className="btn btn-primary" type="submit" disabled={busy}>{busy ? "Sending…" : "Send"}</button></div>
    </form>
  );
}
