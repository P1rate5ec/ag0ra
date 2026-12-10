"use client";
import { useState, type ReactNode } from "react";
import { security, type SecurityOverview, type SetupMethod, type SignedInSession } from "@/lib/api/security";
import { isMock } from "@/lib/api/http";
import { buildAuthorizeUrl } from "@/lib/auth/oidc";
import { clearSession, getSession } from "@/lib/auth/session";
import { useRouter } from "next/navigation";
import { useApi } from "@/lib/useApi";
import { ConfirmButton } from "@/components/Confirm";
import { Glyph } from "@/components/Glyph";
import { Async, timeAgo } from "@/components/ui";

/** Where a "Set up" button goes: the member's own sign-in request with the setup step added (PKCE kept), so they
 * come straight back signed in. Exported for tests. */
export async function setupDestination(method: SetupMethod): Promise<{ url: string; local: boolean }> {
  const link = await security.setup(method);
  if (!isMock() && getSession()?.kind === "oidc") {
    const url = new URL(await buildAuthorizeUrl());
    url.searchParams.set("kc_action", link.action);
    return { url: url.toString(), local: false };
  }
  return { url: link.url, local: link.url.startsWith("/") };
}

function StatusRow({ title, status, on, children }: { title: string; status: string; on: boolean; children?: ReactNode }) {
  return (
    <li className="row" style={{ justifyContent: "space-between" }}>
      <div>
        <strong>{title}</strong>
        <div className="small"><span className={on ? "" : "muted"}>{status}</span></div>
      </div>
      {children && <div className="row">{children}</div>}
    </li>
  );
}

function Devices({ sessions, onChange }: { sessions: SignedInSession[]; onChange: () => void }) {
  const router = useRouter();
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function run(fn: () => Promise<unknown>, done: string) {
    setErr(null);
    try {
      await fn();
      setMsg(done);
      onChange();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "That didn't work. Please try again.");
    }
  }
  return (
    <div className="stack">
      <h3>Signed-in devices</h3>
      {msg && <p role="status" className="alert">{msg}</p>}
      {err && <p role="alert" className="alert alert-error">{err}</p>}
      {sessions.length === 0 ? <p className="small muted">No other signed-in devices.</p> : (
        <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }} aria-label="Signed-in devices">
          {sessions.map((s) => (
            <li key={s.id} className="row" style={{ justifyContent: "space-between" }}>
              <div>
                <strong>{s.device}</strong>{s.current && <span className="tag" style={{ marginLeft: 8 }}>This device</span>}
                <div className="small muted">
                  {s.last_active_at ? `Last active ${timeAgo(s.last_active_at)}` : "Last active: unknown"}
                  {s.started_at ? ` · signed in ${timeAgo(s.started_at)}` : ""}
                </div>
              </div>
              {!s.current && (
                <button type="button" className="btn btn-sm" aria-label={`Sign out ${s.device}`}
                  onClick={() => void run(() => security.endSession(s.id), `Signed out of ${s.device}.`)}>Sign out</button>
              )}
            </li>
          ))}
        </ul>
      )}
      {sessions.length > 0 && (
        <div className="row">
          <ConfirmButton label="Sign out everywhere" yesLabel="Sign out everywhere"
            question="Sign out on every device, including this one? You'll need to sign in again."
            onConfirm={() => run(async () => {
              await security.signOutEverywhere();
              // "Including this one": the tokens this tab holds are dropped too, not left working until they expire.
              clearSession();
              router.replace("/signin");
            }, "Signed out everywhere. Sign in again to keep using Agora.")} />
        </div>
      )}
      <p className="small muted">See a device you don&apos;t recognise? Sign it out, then change your password.</p>
    </div>
  );
}

function Body({ o, sessions, reload }: { o: SecurityOverview; sessions: SignedInSession[]; reload: () => void }) {
  const [busy, setBusy] = useState<SetupMethod | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function setup(method: SetupMethod) {
    setBusy(method);
    setErr(null);
    try {
      const dest = await setupDestination(method);
      if (dest.local && isMock()) {
        setMsg("Done. Your sign-in settings are updated.");
        reload();
        setBusy(null);
        return;
      }
      window.location.assign(dest.url);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not open sign-in settings");
      setBusy(null);
    }
  }
  const btn = (method: SetupMethod, label: string, opts: { primary?: boolean; disabled?: boolean } = {}) => (
    <button type="button" className={`btn btn-sm${opts.primary ? " btn-primary" : ""}`} disabled={busy !== null || opts.disabled}
      onClick={() => void setup(method)}>{busy === method ? "Opening…" : label}</button>
  );
  const left = o.recovery_codes_left;
  const codesStatus = !o.recovery_codes ? "Not set up"
    : left === null ? "Saved" : left <= 3 ? `Only ${left} left: make a new set` : `${left} codes left`;
  const open = o.checkup.filter((i) => !i.done);
  return (
    <>
      {msg && <p role="status" className="alert">{msg}</p>}
      {err && <p role="alert" className="alert alert-error">{err}</p>}
      <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }} aria-label="Sign-in methods">
        <StatusRow title="Password" on={o.password}
          status={o.password ? (o.password_set_at ? `Set ${timeAgo(o.password_set_at)}` : "Set") : "You sign in with another account"}>
          {btn("password", o.password ? "Change" : "Set a password")}
        </StatusRow>
        <StatusRow title="Authenticator app" on={o.authenticator_app}
          status={o.authenticator_app ? "On: you'll enter a code from the app when you sign in" : "Off"}>
          {!o.authenticator_app && btn("totp", "Set up", { primary: true })}
        </StatusRow>
        <StatusRow title="Passkeys" on={o.passkeys > 0}
          status={o.passkeys > 0 ? `${o.passkeys} saved: sign in with your fingerprint, face or device PIN` : "None yet"}>
          {btn("passkey", o.passkeys > 0 ? "Add another" : "Set up")}
        </StatusRow>
        <StatusRow title="Recovery codes" on={o.recovery_codes && (left === null || left > 3)} status={codesStatus}>
          {btn("recovery-codes", o.recovery_codes ? "Regenerate" : "Set up", { disabled: !o.two_factor && !o.recovery_codes })}
        </StatusRow>
      </ul>
      <details className="small">
        <summary>What are recovery codes?</summary>
        <p>
          Recovery codes let you sign in if you lose your phone or authenticator app. You get about 10 one-time codes.
          Save them somewhere safe, like a password manager or a printed page. Each code works once. When only a few are
          left, make a new set: the old codes stop working.
          {!o.two_factor && !o.recovery_codes && " Turn on the authenticator app first; recovery codes back it up."}
        </p>
      </details>
      <Devices sessions={sessions} onChange={reload} />
      <div className="stack">
        <h3>Security checkup</h3>
        {open.length === 0 ? <p className="small">All done. Your account is well protected.</p> : (
          <ul aria-label="Security checkup" className="small">
            {o.checkup.map((i) => (
              <li key={i.key}>
                <span aria-hidden="true">{i.done ? "✓ " : "○ "}</span>
                <span className="sr-only">{i.done ? "Done: " : "To do: "}</span>
                {i.title}
              </li>
            ))}
          </ul>
        )}
        <p className="small muted">We&apos;ll notify you when someone signs in from a new device or your sign-in settings change.</p>
      </div>
    </>
  );
}

/** Settings section: sign-in methods, recovery codes, signed-in devices and a short checkup. */
export function SecuritySection() {
  const state = useApi(async () => {
    const [o, sessions] = await Promise.all([security.overview(), security.sessions()]);
    return { o, sessions };
  });
  return (
    <section id="security" className="card stack" aria-labelledby="security-h">
      <h2 id="security-h" className="gh"><Glyph k="protect" />Security</h2>
      <p className="small muted">Keep your account yours: add a second step at sign-in, save recovery codes and check where you&apos;re signed in.</p>
      <Async state={state}>{(d) => <Body o={d.o} sessions={d.sessions} reload={state.reload} />}</Async>
    </section>
  );
}
