"use client";
import { useState, type FormEvent } from "react";
import { securemsg, type SecureConfig, type Suite } from "@/lib/api/securemsg";
import { SecureDevice, hasDevice } from "@/lib/securemsg/client";
import { forgetBlob, MIN_PASSPHRASE, type KeyValueStore } from "@/lib/securemsg/localStore";
import { Glyph } from "@/components/Glyph";
import { ConfirmButton } from "@/components/Confirm";

export const MODE_LABELS: Record<Suite, string> = {
  openpgp: "Standard (OpenPGP)",
  "agora-e2e/v1": "Post-quantum (preview)",
};

/** Make this browser a secure-messages device, or unlock it. Keys are generated here; only public keys are sent. */
export function DeviceSetup({ userId, config, store, onReady }: {
  userId: string; config: SecureConfig; store: KeyValueStore; onReady: (d: SecureDevice) => void;
}) {
  const [existing, setExisting] = useState(() => hasDevice(store, userId));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [mode, setMode] = useState<Suite>(config.default_suite);
  const [importing, setImporting] = useState(false);
  // The post-quantum suite is offered only when the server says it is switched on.
  const modes = config.suites.filter((s) => s === "openpgp" || config.pq_enabled);

  async function guard(fn: () => Promise<void>) {
    setBusy(true);
    setErr(null);
    try { await fn(); } catch (x) { setErr(x instanceof Error ? x.message : "Something went wrong"); } finally { setBusy(false); }
  }
  function create(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const pass = String(fd.get("pass1") ?? "");
    if (pass !== String(fd.get("pass2") ?? "")) { setErr("The passphrases do not match"); return; }
    if (pass.length < MIN_PASSPHRASE) { setErr(`Use a passphrase of at least ${MIN_PASSPHRASE} characters`); return; }
    const importPrivateKey = importing ? String(fd.get("import_key") ?? "").trim() : "";
    void guard(async () => onReady(await SecureDevice.create({
      api: securemsg, store, userId, mode, passphrase: pass,
      ...(importPrivateKey ? { importPrivateKey, importPassphrase: String(fd.get("import_pass") ?? "") } : {}),
    })));
  }
  function unlock(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const pass = String(new FormData(e.currentTarget).get("pass") ?? "");
    void guard(async () => {
      const d = await SecureDevice.unlock(securemsg, store, userId, pass);
      await d.rotateIfDue().catch(() => false);
      onReady(d);
    });
  }
  function forget() {
    if (!existing) return;
    void guard(async () => {
      await securemsg.revoke(existing.device_id).catch(() => undefined);
      forgetBlob(store, userId);
      setExisting(null);
    });
  }

  if (existing) {
    return (
      <form className="card stack" onSubmit={unlock} aria-label="Unlock secure messages">
        <h2><Glyph k="key" /> Unlock this device</h2>
        <p className="small muted">Your keys and messages on this device are locked with your passphrase. Agora does not have it and cannot reset it.</p>
        <div className="field"><label htmlFor="sm-pass">Passphrase</label><input id="sm-pass" name="pass" type="password" autoComplete="current-password" required /></div>
        {err && <p role="alert" className="alert alert-error">{err}</p>}
        <div className="row">
          <button className="btn btn-primary" disabled={busy}>{busy ? "Unlocking…" : "Unlock"}</button>
          <ConfirmButton label="Remove this device" disabled={busy} yesLabel="Remove" question="Remove this device? Messages stored on it are deleted and cannot be recovered." onConfirm={forget} />
        </div>
      </form>
    );
  }
  return (
    <form className="card stack" onSubmit={create} aria-label="Set up secure messages">
      <h2><Glyph k="key" /> Set up secure messages on this device</h2>
      <p className="small muted">Your keys are made in this browser. Only the public key is sent to Agora; the private key never leaves this device.
        Choose a passphrase you will remember: if you lose it, messages on this device cannot be recovered by anyone, including Agora.</p>
      {modes.length > 1 && (
        <div className="field"><label htmlFor="sm-mode">Encryption</label>
          <select id="sm-mode" value={mode} onChange={(e) => setMode(e.target.value as Suite)}>
            {modes.map((m) => <option key={m} value={m}>{MODE_LABELS[m]}</option>)}
          </select>
          <span className="small muted">You can only message people whose devices use the same kind of encryption.</span>
        </div>
      )}
      <div className="field"><label htmlFor="sm-p1">Passphrase (at least {MIN_PASSPHRASE} characters)</label><input id="sm-p1" name="pass1" type="password" autoComplete="new-password" required minLength={MIN_PASSPHRASE} /></div>
      <div className="field"><label htmlFor="sm-p2">Passphrase again</label><input id="sm-p2" name="pass2" type="password" autoComplete="new-password" required /></div>
      {mode === "openpgp" && (
        <label className="check"><input type="checkbox" checked={importing} onChange={(e) => setImporting(e.target.checked)} /> Use my own OpenPGP key instead of making a new one</label>
      )}
      {importing && mode === "openpgp" && (
        <>
          <div className="field"><label htmlFor="sm-imp">Your private key (ASCII armour). It is read here and never sent.</label><textarea id="sm-imp" name="import_key" rows={5} required /></div>
          <div className="field"><label htmlFor="sm-imp-pass">That key&rsquo;s current passphrase</label><input id="sm-imp-pass" name="import_pass" type="password" autoComplete="off" /></div>
        </>
      )}
      {err && <p role="alert" className="alert alert-error">{err}</p>}
      <div><button className="btn btn-primary" disabled={busy}>{busy ? "Making keys…" : "Create keys on this device"}</button></div>
    </form>
  );
}
