"use client";
// "Your data": download everything, deactivate, delete with a 30-day grace period (and cancel), or delete now.
// API: lib/api/privacy.ts (services/agora/modules/account).
import { useState } from "react";
import { privacy, type Lifecycle } from "@/lib/api/privacy";
import { useApi } from "@/lib/useApi";
import { useAuth } from "@/lib/auth/AuthProvider";
import { Async } from "@/components/ui";
import { ConfirmButton } from "@/components/Confirm";
import { Glyph } from "@/components/Glyph";
import { useT } from "@/lib/i18n";
import { isReauthRequired, startReauth } from "@/lib/vault/keyChange";
import { forgetWrappedIdentity } from "@/lib/vault/crypto";

function day(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" });
}

export function DataControlsSection() {
  const state = useApi(() => privacy.lifecycle());
  const t = useT();
  return (
    <section id="data" className="card stack" aria-labelledby="data-h">
      <h2 id="data-h" className="gh"><Glyph k="resources" />{t("settings.data.title")}</h2>
      <Async state={state}>{(l) => <Controls life={l} onChange={state.setData} />}</Async>
    </section>
  );
}

function Controls({ life, onChange }: { life: Lifecycle; onChange: (l: Lifecycle) => void }) {
  const { signOut, session } = useAuth();
  const [msg, setMsg] = useState<string | null>(null);
  const [reauth, setReauth] = useState(false);
  const [typed, setTyped] = useState("");
  const t = useT();
  const word = t("settings.data.confirmWord");
  const fail = (e: unknown) => {
    // Export and instant delete need a sign-in from the last few minutes (audit N16). Ask before leaving the page
    // (review R4): the member may want to finish something here first; sign-in brings them back to this page.
    setReauth(false);
    if (isReauthRequired(e)) {
      setMsg("For your safety, please sign in again, then repeat this.");
      setReauth(true);
      return;
    }
    setMsg(e instanceof Error ? e.message : "Something went wrong. Please try again.");
  };

  async function download() {
    setMsg("Preparing your data…");
    try {
      const { blob, filename } = await privacy.exportFile();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      a.click();
      URL.revokeObjectURL(url);
      setMsg("Your data is downloaded. The file lists what it holds and what to export elsewhere.");
    } catch (e) { fail(e); }
  }

  return (
    <>
      {life.deletion_scheduled_at && (
        <div className="alert" role="alert">
          <p style={{ margin: 0 }}>Your account will be deleted on <strong>{day(life.deletion_scheduled_at)}</strong>. Until then it is hidden.</p>
          <div className="row">
            <button type="button" className="btn btn-sm btn-primary" onClick={async () => {
              try { onChange(await privacy.cancelDeletion()); setMsg("Deletion cancelled. Welcome back."); } catch (e) { fail(e); }
            }}>Keep my account</button>
          </div>
        </div>
      )}
      {life.status === "deactivated" && !life.deletion_scheduled_at && (
        <div className="alert" role="alert">
          <p style={{ margin: 0 }}>Your account is deactivated: your profile is hidden and chat and feed are paused.</p>
          <div className="row">
            <button type="button" className="btn btn-sm btn-primary" onClick={async () => {
              try { onChange(await privacy.reactivate()); setMsg("Your account is active again."); } catch (e) { fail(e); }
            }}>Reactivate my account</button>
          </div>
        </div>
      )}

      <div className="stack">
        <h3 style={{ margin: 0 }}>Download your data</h3>
        <p className="small muted">One file with everything Agora holds about you, your chat messages and feed posts where available, and a list of what is included.</p>
        <div className="row"><button type="button" className="btn btn-sm" onClick={download}>{t("settings.data.download")}</button></div>
      </div>

      {life.status !== "deactivated" && (
        <div className="stack">
          <h3 style={{ margin: 0 }}>Take a break</h3>
          <p className="small muted">Deactivating hides your profile and pauses your chat and feed accounts. Nothing is deleted. Sign in any time to come back.</p>
          <div className="row">
            <ConfirmButton label="Deactivate my account" question="Hide your account until you sign in again?" yesLabel="Deactivate"
              onConfirm={async () => {
                try { await privacy.deactivate(); signOut(); } catch (e) { fail(e); }
              }} />
          </div>
        </div>
      )}

      {!life.deletion_scheduled_at && (
        <div className="stack">
          <h3 style={{ margin: 0 }}>Delete your account</h3>
          <p className="small muted">Your account is hidden at once and deleted after 30 days, with your linked chat and feed accounts. Change your mind within 30 days by signing in and choosing Keep my account.</p>
          <div className="row">
            <ConfirmButton label="Delete my account in 30 days" question="Hide your account now and delete it in 30 days?" yesLabel="Delete in 30 days"
              onConfirm={async () => {
                try {
                  const r = await privacy.scheduleDeletion();
                  onChange({ status: "deactivated", deactivated_at: life.deactivated_at ?? new Date().toISOString(), deletion_scheduled_at: r.deletion_scheduled_at });
                  setMsg("Deletion scheduled. You will be signed out.");
                  signOut();
                } catch (e) { fail(e); }
              }} />
          </div>
        </div>
      )}

      <form className="stack" onSubmit={async (e) => {
        e.preventDefault();
        if (typed !== word) return;
        try {
          await privacy.deleteNow();
          // The account is gone: its vault key copy in this browser goes too (review R2).
          if (session?.userId) await forgetWrappedIdentity(session.userId).catch(() => undefined);
          signOut();
        } catch (err) { fail(err); }
      }}>
        <div className="field">
          <label htmlFor="del-now-confirm">{t("settings.data.deleteLabel", { word })}</label>
          <span className="hint">{t("settings.data.deleteHint")}</span>
          <input id="del-now-confirm" type="text" value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" />
        </div>
        <div className="row"><button className="btn btn-danger btn-sm" type="submit" disabled={typed !== word}>{t("settings.data.delete")}</button></div>
      </form>
      <p role="status" className="small muted" style={{ margin: 0 }}>{msg}</p>
      {reauth && (
        <div className="row">
          <button type="button" className="btn btn-sm btn-primary" onClick={() => void startReauth()}>Sign in again</button>
          <button type="button" className="btn btn-sm" onClick={() => { setReauth(false); setMsg(null); }}>Not now</button>
        </div>
      )}
    </>
  );
}
