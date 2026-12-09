"use client";
import { useState, type FormEvent } from "react";
import { requests, vault } from "@/lib/api";
import type { VaultEntry } from "@/lib/api/vault";
import { useApi } from "@/lib/useApi";
import { useAuth } from "@/lib/auth/AuthProvider";
import { decryptEntry, decryptMeta, encryptEntry, unwrapKey, wrapKey, type Identity } from "@/lib/vault/crypto";
import { timeAgo, EmptyState, StatusTag } from "@/components/ui";
import { downloadJson } from "./download";
import { Watermarked } from "./Watermarked";
import { ConfirmButton } from "@/components/Confirm";
import { KeyCheck, type KeyState } from "./KeyCheck";

interface Opened { id: string; title: string; text: string }

export function VaultEntries({ identity }: { identity: Identity }) {
  const { session } = useAuth();
  const list = useApi(async () => {
    const entries = await vault.list();
    // Titles are encrypted too: decrypt them locally with each entry's key.
    return Promise.all(entries.map(async (e) => ({ ...e, title: await titleOf(e, identity) })));
  }, [identity.publicKeyB64]);
  const [opened, setOpened] = useState<Opened | null>(null);
  const [sharing, setSharing] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function create(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const fd = new FormData(form);
    setBusy(true);
    setErr(null);
    try {
      const { body } = await encryptEntry(String(fd.get("content")), identity.publicKeyB64, { title: String(fd.get("title") || "") || undefined, kind: String(fd.get("kind") || "idea") });
      await vault.create(body);
      form.reset();
      list.reload();
    } catch (x) {
      setErr(x instanceof Error ? x.message : "Could not save");
    } finally {
      setBusy(false);
    }
  }
  async function open(e: VaultEntry & { title: string }) {
    setErr(null);
    try {
      const full = await vault.get(e.id);
      const k = await unwrapKey(full.owner_wrapped_key!, identity);
      setOpened({ id: e.id, title: e.title, text: await decryptEntry(full.ciphertext!, full.nonce!, k) });
    } catch (x) {
      setErr(x instanceof Error ? `Could not decrypt: ${x.message}` : "Could not decrypt");
    }
  }
  async function proof(id: string) {
    try {
      downloadJson(`agora-proof-${id}.json`, await vault.proof(id));
    } catch (x) {
      setErr(x instanceof Error ? x.message : "No proof yet");
    }
  }
  async function remove(id: string) {
    await vault.remove(id).catch((x: unknown) => setErr(x instanceof Error ? x.message : "Failed"));
    list.reload();
  }

  return (
    <div className="stack">
      {err && <p role="alert" className="alert alert-error">{err}</p>}
      <form className="card stack" onSubmit={create} aria-label="New vault entry">
        <h2>New entry</h2>
        <div className="field"><label htmlFor="ve-title">Title (encrypted)</label><input id="ve-title" name="title" type="text" /></div>
        <div className="field">
          <label htmlFor="ve-kind">Kind</label>
          <select id="ve-kind" name="kind"><option>idea</option><option>data</option><option>method</option></select>
        </div>
        <div className="field"><label htmlFor="ve-content">Content</label><textarea id="ve-content" name="content" required /></div>
        <button className="btn btn-primary" disabled={busy}>{busy ? "Encrypting…" : "Encrypt and seal"}</button>
      </form>
      {opened && <Watermarked text={`${opened.title ? `${opened.title}\n\n` : ""}${opened.text}`} watermark="owner copy" viewer={session?.userId ?? "you"} onClose={() => setOpened(null)} />}
      <section className="card" aria-label="My entries">
        <h2>My entries</h2>
        {list.error ? <p role="alert" className="alert alert-error">{list.error}</p>
          : list.loading || !list.data ? <p className="muted">Loading…</p>
          : list.data.length === 0 ? <EmptyState k="storehouse" text="Nothing here yet. Your first entry is sealed with a timestamp when you save it." />
          : (
            <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
              {list.data.map((e) => (
                <li key={e.id} className="stack" style={{ gap: 6 }}>
                  <div className="spread">
                    <div>
                      <strong>{e.title || "Untitled entry"}</strong>
                      <div className="row small muted">
                        <span className="tag">{e.kind}</span>
                        <span title={e.sha256}>sha256 {e.sha256.slice(0, 12)}…</span>
                        <span>sealed {e.timestamp ? timeAgo(e.timestamp) : "pending"}</span>
                      </div>
                    </div>
                    <div className="row">
                      <button className="btn btn-sm" onClick={() => open(e)}>View</button>
                      <button className="btn btn-sm" onClick={() => setSharing(sharing === e.id ? null : e.id)}>Share</button>
                      <button className="btn btn-sm" onClick={() => proof(e.id)}>Download proof</button>
                      <ConfirmButton label="Delete" yesLabel="Delete" question="Delete this entry and all its shares? The seal (a bare hash) stays as evidence." onConfirm={() => remove(e.id)} />
                    </div>
                  </div>
                  {sharing === e.id && <ShareForm entryId={e.id} identity={identity} onDone={() => setSharing(null)} />}
                </li>
              ))}
            </ul>
          )}
      </section>
    </div>
  );
}

async function titleOf(e: VaultEntry, id: Identity): Promise<string> {
  if (!e.encrypted_meta) return "";
  try {
    const full = await vault.get(e.id);
    const k = await unwrapKey(full.owner_wrapped_key!, id);
    return String((await decryptMeta(e.encrypted_meta, k)).title ?? "");
  } catch {
    return "";
  }
}

function ShareForm({ entryId, identity, onDone }: { entryId: string; identity: Identity; onDone: () => void }) {
  const conns = useApi(() => requests.connections(), []);
  const shares = useApi(() => vault.shares(entryId), [entryId]);
  const [msg, setMsg] = useState<string | null>(null);
  const [rid, setRid] = useState<string>("");
  const [keyState, setKeyState] = useState<KeyState | null>(null);
  const [ack, setAck] = useState(false);
  const recipient = rid || conns.data?.[0]?.user_id || "";
  const recipientName = conns.data?.find((c) => c.user_id === recipient)?.display_name ?? "This connection";
  async function share(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const hours = Number(fd.get("hours"));
    try {
      if (!keyState) throw new Error("This connection has not set up a vault key yet");
      if (keyState.inconsistent) throw new Error("This key failed its fingerprint check; not shared");
      if (keyState.needsAck && !ack) throw new Error("Their key changed: compare the safety number, then tick the box to share");
      const full = await vault.get(entryId);
      const k = await unwrapKey(full.owner_wrapped_key!, identity);
      // wrap to exactly the key whose fingerprint is shown above; the server refuses if it changed meanwhile
      await vault.share(entryId, recipient, await wrapKey(k, keyState.publicKey), hours,
        { recipient_fingerprint: keyState.fingerprint, acknowledge_key_change: keyState.needsAck && ack });
      setMsg("Shared: view-only, watermarked, expiring.");
      shares.reload();
    } catch (x) {
      setMsg(x instanceof Error ? x.message : "Could not share");
    }
  }
  return (
    <div className="card stack">
      <form onSubmit={share} className="row" aria-label="Share entry">
        <label htmlFor={`sh-${entryId}`} className="sr-only">Connection</label>
        <select id={`sh-${entryId}`} name="recipient" required style={{ maxWidth: 240 }} value={recipient}
          onChange={(ev) => { setRid(ev.target.value); setAck(false); setKeyState(null); }}>
          {(conns.data ?? []).map((c) => <option key={c.user_id} value={c.user_id}>{c.display_name}</option>)}
        </select>
        <label htmlFor={`hr-${entryId}`} className="sr-only">Expires after</label>
        <select id={`hr-${entryId}`} name="hours" defaultValue="72" style={{ maxWidth: 160 }}>
          <option value="24">24 hours</option><option value="72">3 days</option><option value="168">7 days</option><option value="720">30 days</option><option value="2160">90 days (max)</option>
        </select>
        <button className="btn btn-sm btn-primary" disabled={!conns.data?.length || !keyState || keyState.inconsistent || (keyState.needsAck && !ack)}>Share</button>
        <button type="button" className="btn btn-sm" onClick={onDone}>Close</button>
      </form>
      {conns.data?.length === 0 && <p className="small muted">You can only share with connections.</p>}
      {recipient && <KeyCheck userId={recipient} name={recipientName} myPublicKey={identity.publicKeyB64} onState={setKeyState} />}
      {keyState?.needsAck && (
        <label className="row small">
          <input type="checkbox" checked={ack} onChange={(ev) => setAck(ev.target.checked)} /> I compared the safety number with {recipientName}; share with their new key
        </label>
      )}
      {msg && <p role="status" className="small">{msg}</p>}
      {(shares.data ?? []).map((s) => (
        <div key={s.id} className="row small">
          <span>{s.recipient_id}</span><StatusTag status={s.state} />
          {s.recipient_key_changed && <span className="tag" title="They replaced the key this share was wrapped to; share again if they cannot open it">key changed</span>}<span className="muted">until {new Date(s.expires_at).toLocaleString()}</span>
          {s.state === "active" && <button className="btn btn-sm" onClick={() => vault.revoke(s.id).then(shares.reload)}>Revoke</button>}
        </div>
      ))}
    </div>
  );
}
