"use client";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { requests } from "@/lib/api";
import { securemsg } from "@/lib/api/securemsg";
import type { LocalMessage, SecureDevice } from "@/lib/securemsg/client";
import { useApi } from "@/lib/useApi";
import { Async, EmptyState, timeAgo } from "@/components/ui";
import { VerifyContact } from "./VerifyContact";
import { MODE_LABELS } from "./DeviceSetup";
import { ConfirmButton } from "@/components/Confirm";

export const EXPIRY_CHOICES: [number, string][] = [[0, "Keep"], [3600, "1 hour"], [86400, "1 day"], [7 * 86400, "7 days"]];

export function expiryText(m: LocalMessage, now = Date.now()): string | null {
  if (!m.expires_at) return null;
  const s = Math.max(0, Math.round((Date.parse(m.expires_at) - now) / 1000));
  if (s < 3600) return `disappears in ${Math.max(1, Math.round(s / 60))} min`;
  if (s < 86400) return `disappears in ${Math.round(s / 3600)} h`;
  return `disappears in ${Math.round(s / 86400)} d`;
}

function Conversation({ device, conv, names, onSent }: { device: SecureDevice; conv: string; names: Record<string, string>; onSent: () => void }) {
  const c = device.data.conversations[conv]!;
  const msgs = device.messages(conv);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [verifyOpen, setVerifyOpen] = useState(false);
  const label = (u: string) => names[u] ?? u;
  async function send(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const fd = new FormData(form);
    setBusy(true);
    setErr(null);
    try {
      const ttl = Number(fd.get("expiry") ?? 0);
      await device.send(conv, String(fd.get("body") ?? ""), ttl || undefined);
      form.reset();
      onSent();
    } catch (x) {
      setErr(x instanceof Error ? x.message : "Could not send");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="card stack" aria-label={`Conversation with ${c.participants.map(label).join(", ")}`}>
      <div className="spread">
        <h2>{c.participants.map(label).join(", ")}</h2>
        <button type="button" className="btn btn-sm" onClick={() => setVerifyOpen((v) => !v)}>{verifyOpen ? "Hide safety numbers" : "Verify"}</button>
      </div>
      {/* Always mounted so a changed safety number is shown even when the panel is closed. */}
      <div hidden={!verifyOpen} className="stack">
        {c.participants.map((u) => <VerifyContact key={u} device={device} userId={u} name={label(u)} />)}
      </div>
      {msgs.length === 0 ? <EmptyState k="key" text="No messages yet. Only the people in this conversation can read what you send." /> : (
        <ol className="stack" style={{ listStyle: "none", padding: 0 }} aria-label="Messages">
          {msgs.map((m) => (
            <li key={m.id} className={m.outgoing ? "card" : "notice"} style={{ marginLeft: m.outgoing ? "auto" : 0, maxWidth: "80%" }}>
              <div className="spread small"><strong>{m.outgoing ? "You" : label(m.from_user)}</strong><span className="muted">{timeAgo(new Date(m.sent).toISOString())}</span></div>
              <p style={{ whiteSpace: "pre-wrap", margin: "4px 0" }}>{m.body}</p>
              <div className="row">
                {expiryText(m) && <span className="tag">{expiryText(m)}</span>}
                {m.outgoing && m.server_expires_at && <span className="small muted">Undelivered copies are deleted {new Date(m.server_expires_at).toLocaleDateString()}</span>}
              </div>
            </li>
          ))}
        </ol>
      )}
      <form className="stack" onSubmit={send} aria-label="Write a secure message">
        <div className="field"><label htmlFor="sm-body">Message</label><textarea id="sm-body" name="body" rows={3} required maxLength={100000} /></div>
        <div className="row">
          <div className="field"><label htmlFor="sm-exp">Disappear after</label>
            <select id="sm-exp" name="expiry" defaultValue="0">{EXPIRY_CHOICES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></div>
          <button className="btn btn-primary" disabled={busy}>{busy ? "Encrypting…" : "Send encrypted"}</button>
        </div>
        {err && <p role="alert" className="alert alert-error">{err}</p>}
      </form>
    </section>
  );
}

function Devices({ device }: { device: SecureDevice }) {
  const list = useApi(() => securemsg.myDevices(), []);
  return (
    <details className="card">
      <summary>My devices</summary>
      <Async state={list}>
        {(d) => (
          <ul className="stack" style={{ listStyle: "none", padding: 0 }}>
            {d.devices.map((x) => (
              <li key={x.device_id} className="spread">
                <span>{x.device_id === device.deviceId ? "This browser" : "Another device"} · {MODE_LABELS[x.suite] ?? x.suite}</span>
                {x.device_id !== device.deviceId && (
                  <ConfirmButton label="Revoke" yesLabel="Revoke" question="Revoke this device? It will stop receiving secure messages."
                    onConfirm={async () => { await securemsg.revoke(x.device_id); list.reload(); }} />
                )}
              </li>
            ))}
          </ul>
        )}
      </Async>
      <p className="small muted">A device you do not recognise can read new messages sent to you. Revoke it and sign out everywhere.</p>
    </details>
  );
}

/** Conversations stored on this device, a new-conversation picker, and the open conversation. */
export function SecureInbox({ device, onLock }: { device: SecureDevice; onLock: () => void }) {
  const connections = useApi(() => requests.connections(), []);
  const names = Object.fromEntries((connections.data ?? []).map((c) => [c.user_id, c.display_name]));
  const [open, setOpen] = useState<string | null>(null);
  const [, setVersion] = useState(0);
  const [note, setNote] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const refresh = () => setVersion((v) => v + 1);

  const sync = useCallback(async () => {
    try {
      const r = await device.sync();
      if (r.rejected) setNote(`${r.rejected} message${r.rejected === 1 ? "" : "s"} could not be verified and ${r.rejected === 1 ? "was" : "were"} discarded unread.`);
      setVersion((v) => v + 1);
    } catch (x) {
      setErr(x instanceof Error ? x.message : "Could not check for messages");
    }
  }, [device]);
  useEffect(() => {
    const first = setTimeout(() => { void sync(); }, 0);
    const t = setInterval(() => { void sync(); }, 30_000);
    const p = setInterval(() => { if (device.purgeExpired()) { void device.persist(); setVersion((v) => v + 1); } }, 60_000);
    return () => { clearTimeout(first); clearInterval(t); clearInterval(p); };
  }, [device, sync]);

  async function start(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const ids = new FormData(e.currentTarget).getAll("with").map(String);
    try {
      const c = await device.startConversation(ids);
      setOpen(c.conv);
      refresh();
    } catch (x) {
      setErr(x instanceof Error ? x.message : "Could not start the conversation");
    }
  }
  const convs = device.conversations();
  const label = (u: string) => names[u] ?? u;
  return (
    <div className="stack">
      <div className="spread">
        <span className="small muted">Device unlocked · {MODE_LABELS[device.mode]}</span>
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={() => void sync()}>Check for messages</button>
          {device.keyBackup() && <button type="button" className="btn btn-sm" onClick={() => {
            const url = URL.createObjectURL(new Blob([device.keyBackup()!], { type: "text/plain" }));
            const a = document.createElement("a");
            a.href = url;
            a.download = "agora-secure-key.asc";
            a.click();
            URL.revokeObjectURL(url);
          }}>Download key backup</button>}
          <button type="button" className="btn btn-sm" onClick={onLock}>Lock</button>
        </div>
      </div>
      {note && <p className="alert" role="status">{note}</p>}
      {err && <p role="alert" className="alert alert-error">{err}</p>}
      <div className="grid" style={{ gridTemplateColumns: "minmax(14em, 1fr) 3fr", alignItems: "start" }}>
        <div className="stack">
          <form className="card stack" onSubmit={start} aria-label="New conversation">
            <strong>New conversation</strong>
            {(connections.data ?? []).length === 0 ? <p className="small muted">Connect with someone first; you can message connections and people in your groups.</p> : (
              <fieldset className="stack" style={{ border: 0, padding: 0 }}>
                <legend className="small muted">With</legend>
                {connections.data!.map((c) => <label key={c.user_id} className="check"><input type="checkbox" name="with" value={c.user_id} /> {c.display_name}</label>)}
              </fieldset>
            )}
            <div><button className="btn btn-sm" disabled={!(connections.data ?? []).length}>Start</button></div>
          </form>
          {convs.length === 0 ? <EmptyState k="key" text="No secure conversations on this device." /> : (
            <ul className="stack" style={{ listStyle: "none", padding: 0 }} aria-label="Conversations">
              {convs.map((c) => (
                <li key={c.conv}>
                  <button type="button" className="card" aria-current={open === c.conv} onClick={() => setOpen(c.conv)}
                    style={{ width: "100%", textAlign: "left", cursor: "pointer", font: "inherit", color: "inherit",
                      borderColor: open === c.conv ? "var(--primary)" : undefined, background: open === c.conv ? "var(--wash)" : undefined }}>
                    <span style={{ display: "block" }}>{c.participants.map(label).join(", ")}</span>
                    <span className="small muted" style={{ display: "block" }}>{c.last ? `${c.last.outgoing ? "You: " : ""}${c.last.body.slice(0, 60)}` : "No messages"}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          <Devices device={device} />
        </div>
        {open && device.data.conversations[open]
          ? <Conversation key={open} device={device} conv={open} names={names} onSent={refresh} />
          : <EmptyState k="key" text="Choose a conversation." />}
      </div>
    </div>
  );
}
