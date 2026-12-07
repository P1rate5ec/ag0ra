"use client";
// Notification extras for Settings: pause all, quiet hours, e-mail in use, browser notifications, test.
// API: lib/api/notifyprefs.ts (services/agora/modules/notifications/router.py).
import { useEffect, useState } from "react";
import { disableBrowserPush, enableBrowserPush, notifyPrefs, remaining, type NotificationControls, type PauseChoice } from "@/lib/api/notifyprefs";
import { useApi } from "@/lib/useApi";
import { Async } from "@/components/ui";
import { Glyph } from "@/components/Glyph";

const PAUSES: { v: PauseChoice; label: string }[] = [
  { v: "1h", label: "1 hour" }, { v: "8h", label: "8 hours" }, { v: "24h", label: "24 hours" }, { v: "forever", label: "Until I turn them back on" },
];

function Status({ msg }: { msg: string | null }) {
  return <p role="status" className="small muted" style={{ margin: 0 }}>{msg}</p>;
}

function errText(e: unknown): string {
  return e instanceof Error ? e.message : "Something went wrong. Please try again.";
}

function browserZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

function zones(current: string): string[] {
  const intl = Intl as unknown as { supportedValuesOf?: (k: string) => string[] };
  const all = intl.supportedValuesOf ? intl.supportedValuesOf("timeZone") : [];
  return Array.from(new Set([current, browserZone(), "UTC", ...all]));
}

export function NotificationExtrasSection() {
  const state = useApi(() => notifyPrefs.controls());
  return (
    <section id="notification-extras" className="card stack" aria-labelledby="notif-extras-h">
      <h2 id="notif-extras-h" className="gh"><Glyph k="report" />Pause, quiet hours and delivery</h2>
      <Async state={state}>{(c) => <Controls initial={c} onChange={state.setData} />}</Async>
    </section>
  );
}

function Controls({ initial, onChange }: { initial: NotificationControls; onChange: (c: NotificationControls) => void }) {
  const c = initial;
  const merge = (p: Partial<NotificationControls>) => onChange({ ...c, ...p });
  return (
    <>
      <p className="small muted">Security notices about your account always reach you, even when notifications are paused or quiet.</p>
      <PauseBlock c={c} merge={merge} />
      <QuietBlock c={c} merge={merge} />
      <EmailBlock c={c} merge={merge} />
      <BrowserBlock c={c} merge={merge} />
    </>
  );
}

type BlockProps = { c: NotificationControls; merge: (p: Partial<NotificationControls>) => void };

function PauseBlock({ c, merge }: BlockProps) {
  const [choice, setChoice] = useState<PauseChoice>("1h");
  const [msg, setMsg] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(t);
  }, []);
  const left = remaining(c.paused_until, now);
  const paused = c.paused_indefinitely || !!left;
  return (
    <fieldset className="stack">
      <legend>Pause all notifications</legend>
      {paused ? (
        <>
          <p className="small">{c.paused_indefinitely ? "Notifications are paused until you turn them back on." : `Notifications are paused for ${left} more.`}
            {" "}New items still collect in your notifications list.</p>
          <div className="row">
            <button type="button" className="btn btn-sm btn-primary" onClick={async () => {
              try { merge(await notifyPrefs.resume()); setMsg("Notifications are back on."); } catch (e) { setMsg(errText(e)); }
            }}>Turn notifications back on</button>
          </div>
        </>
      ) : (
        <div className="row">
          <div className="field">
            <label htmlFor="pause-for">Pause for</label>
            <select id="pause-for" value={choice} onChange={(e) => setChoice(e.target.value as PauseChoice)}>
              {PAUSES.map((p) => <option key={p.v} value={p.v}>{p.label}</option>)}
            </select>
          </div>
          <button type="button" className="btn btn-sm" onClick={async () => {
            try { merge(await notifyPrefs.pause(choice)); setNow(Date.now()); setMsg("Notifications paused."); } catch (e) { setMsg(errText(e)); }
          }}>Pause</button>
        </div>
      )}
      <Status msg={msg} />
    </fieldset>
  );
}

function QuietBlock({ c, merge }: BlockProps) {
  const [on, setOn] = useState(!!(c.quiet_start && c.quiet_end));
  const [start, setStart] = useState(c.quiet_start ?? "22:00");
  const [end, setEnd] = useState(c.quiet_end ?? "07:00");
  const [tz, setTz] = useState(c.timezone || browserZone());
  const [msg, setMsg] = useState<string | null>(null);
  return (
    <form className="stack" aria-labelledby="quiet-h" onSubmit={async (e) => {
      e.preventDefault();
      try {
        merge(await notifyPrefs.setQuietHours(on ? start : null, on ? end : null, tz));
        setMsg(on ? `Quiet from ${start} to ${end} (${tz}).` : "Quiet hours are off.");
      } catch (err) { setMsg(errText(err)); }
    }}>
      <h3 id="quiet-h" className="small" style={{ margin: 0 }}>Quiet hours</h3>
      <p className="small muted">During quiet hours pushes wait until the quiet time ends.</p>
      <label className="check"><input type="checkbox" checked={on} onChange={(e) => setOn(e.target.checked)} /><span>Use quiet hours</span></label>
      <div className="row">
        <div className="field"><label htmlFor="quiet-start">From</label>
          <input id="quiet-start" type="time" value={start} disabled={!on} onChange={(e) => setStart(e.target.value)} required={on} /></div>
        <div className="field"><label htmlFor="quiet-end">Until</label>
          <input id="quiet-end" type="time" value={end} disabled={!on} onChange={(e) => setEnd(e.target.value)} required={on} /></div>
        <div className="field"><label htmlFor="quiet-tz">Time zone</label>
          <select id="quiet-tz" value={tz} onChange={(e) => setTz(e.target.value)}>
            {zones(tz).map((z) => <option key={z} value={z}>{z}</option>)}
          </select></div>
      </div>
      <div className="row"><button type="submit" className="btn btn-sm btn-primary">Save quiet hours</button></div>
      <Status msg={msg} />
    </form>
  );
}

function EmailBlock({ c, merge }: BlockProps) {
  const [msg, setMsg] = useState<string | null>(null);
  const e = c.email;
  const toggle = async (patch: { email_opt_out?: boolean; email_include_body?: boolean }, done: string) => {
    try {
      const p = await notifyPrefs.setEmail(patch);
      const optedOut = !!p.email_opt_out;
      merge({ ...p, email: { ...e, opted_out: optedOut, digest_on: e.digest_kinds.length > 0 && !optedOut } });
      setMsg(done);
    } catch (err) { setMsg(errText(err)); }
  };
  return (
    <fieldset className="stack">
      <legend>E-mail</legend>
      {e.address ? <p className="small">We send e-mail to <strong>{e.address}</strong>.</p>
        : <p className="small">Your account has no e-mail address, so Agora cannot e-mail you.</p>}
      <p className="small muted">
        {e.opted_out ? "You unsubscribed from e-mail digests."
          : e.digest_on ? `Daily digest is on for ${e.digest_kinds.length} kind${e.digest_kinds.length === 1 ? "" : "s"} of notification. Choose them in the notification list in Settings.`
            : "Daily digest is off. Tick \"email digest\" for any kind of notification in Settings to get one."}
      </p>
      <div className="row">
        {e.opted_out
          ? <button type="button" className="btn btn-sm" onClick={() => toggle({ email_opt_out: false }, "E-mail digests can be sent again.")}>Turn e-mail digests back on</button>
          : <button type="button" className="btn btn-sm" onClick={() => toggle({ email_opt_out: true }, "You will get no more e-mail digests.")}>Stop all e-mail digests</button>}
      </div>
      <label className="check"><input type="checkbox" checked={!!c.email_include_body}
        onChange={(ev) => toggle({ email_include_body: ev.target.checked }, ev.target.checked ? "Digests will include message text." : "Digests will show titles only.")} />
        <span>Include message text in e-mail digests (off: titles only)</span></label>
      <Status msg={msg} />
    </fieldset>
  );
}

function BrowserBlock({ c, merge }: BlockProps) {
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<string>) => {
    setBusy(true);
    try { setMsg(await fn()); } catch (e) { setMsg(errText(e)); } finally { setBusy(false); }
  };
  return (
    <fieldset className="stack">
      <legend>Browser and devices</legend>
      <p className="small muted">{c.webpush.subscriptions ? `Browser notifications are on in ${c.webpush.subscriptions} browser${c.webpush.subscriptions === 1 ? "" : "s"}.`
        : "Browser notifications are off. Your browser asks for permission only after you click the button."}</p>
      <div className="row">
        <button type="button" className="btn btn-sm btn-primary" disabled={busy} onClick={() => run(async () => {
          const r = await enableBrowserPush();
          if (r.ok) merge({ webpush: { ...c.webpush, subscriptions: c.webpush.subscriptions + 1 } });
          return r.message;
        })}>Turn on browser notifications</button>
        {c.webpush.subscriptions > 0 && (
          <button type="button" className="btn btn-sm" disabled={busy} onClick={() => run(async () => {
            await disableBrowserPush();
            merge({ webpush: { ...c.webpush, subscriptions: Math.max(0, c.webpush.subscriptions - 1) } });
            return "Browser notifications are off for this browser.";
          })}>Turn off in this browser</button>
        )}
        <button type="button" className="btn btn-sm" disabled={busy} onClick={() => run(async () => {
          const r = await notifyPrefs.test();
          return r.devices ? "Test sent. It should appear in a moment." : "Test added to your notifications list. No browser or phone is set up for push yet.";
        })}>Send a test notification</button>
      </div>
      <Status msg={msg} />
    </fieldset>
  );
}
