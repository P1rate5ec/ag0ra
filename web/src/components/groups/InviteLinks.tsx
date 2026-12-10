"use client";
// Admin: signed, expiring, revocable invite links (Kimi M10, plan Phase 2 item 5) and the group's visibility.
import { useState, type FormEvent } from "react";
import { groups, type GroupVisibility, type InviteLink } from "@/lib/api/groups";
import { groupJoinLink, inviteLinkUrl } from "@/lib/groupLink";
import { useApi } from "@/lib/useApi";

const EXPIRY: { hours: number; label: string }[] = [
  { hours: 24, label: "1 day" },
  { hours: 24 * 7, label: "7 days" },
  { hours: 24 * 30, label: "30 days" },
];
const USES = [1, 5, 10, 25, 50];
const STATUS_TEXT: Record<InviteLink["status"], string> = {
  active: "Active", revoked: "Revoked", expired: "Expired", used_up: "Used up",
};

function errText(e: unknown, fallback: string): string {
  return e instanceof Error ? e.message : fallback;
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState<boolean | null>(null);
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }
  return (
    <>
      <button type="button" className="btn btn-sm" onClick={copy} aria-label={`Copy ${label}`}>Copy</button>
      {copied !== null && <span role="status" className="small">{copied ? "Copied." : "Copy failed: select the link and copy it."}</span>}
    </>
  );
}

export function InviteLinks({ groupId }: { groupId: string }) {
  const list = useApi(() => groups.links(groupId), [groupId]);
  const [uses, setUses] = useState(1);
  const [hours, setHours] = useState(24 * 7);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  async function create(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setMsg(null);
    try {
      await groups.createLink(groupId, { max_uses: uses, expires_in_hours: hours });
      setMsg({ ok: true, text: "Invite link created. Copy it below and send it to the people you want in the group." });
      list.reload();
    } catch (err) {
      setMsg({ ok: false, text: errText(err, "Could not create the link") });
    } finally {
      setBusy(false);
    }
  }
  async function revoke(link: InviteLink) {
    try {
      await groups.revokeLink(groupId, link.id);
      setMsg({ ok: true, text: "Link revoked. It no longer works." });
      list.reload();
    } catch (err) {
      setMsg({ ok: false, text: errText(err, "Could not revoke the link") });
    }
  }

  return (
    <section className="stack" aria-labelledby="links-h">
      <h3 id="links-h" style={{ margin: 0 }}>Invite links</h3>
      <p className="small muted flush">
        Anyone who opens an active link joins the group straight away, so send it only to people you want in.
        Links expire, can be single use, and you can revoke them at any time.
      </p>
      <form className="row" onSubmit={create} aria-label="Create an invite link">
        <label className="small">Uses{" "}
          <select value={uses} onChange={(e) => setUses(Number(e.target.value))}>
            {USES.map((u) => <option key={u} value={u}>{u === 1 ? "Single use" : `Up to ${u} people`}</option>)}
          </select>
        </label>
        <label className="small">Expires after{" "}
          <select value={hours} onChange={(e) => setHours(Number(e.target.value))}>
            {EXPIRY.map((x) => <option key={x.hours} value={x.hours}>{x.label}</option>)}
          </select>
        </label>
        <button className="btn btn-sm btn-primary" type="submit" disabled={busy}>{busy ? "Creating…" : "Create link"}</button>
      </form>
      {msg && <p role={msg.ok ? "status" : "alert"} className={msg.ok ? "small" : "small alert-error"}>{msg.text}</p>}
      {list.error ? (
        <div className="row">
          <p role="alert" className="small alert-error flush">Could not load invite links: {list.error}</p>
          <button type="button" className="btn btn-sm" onClick={list.reload}>Try again</button>
        </div>
      ) : list.loading ? (
        <p className="small muted" aria-live="polite">Loading invite links…</p>
      ) : (list.data ?? []).length === 0 ? (
        <p className="small muted">No invite links yet.</p>
      ) : (
        <ul className="stack" aria-label="Invite links" style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {list.data!.map((l, i) => {
            const url = inviteLinkUrl(l.path);
            const label = `invite link ${i + 1}`;
            return (
              <li key={l.id} className="stack" style={{ gap: 4 }}>
                <div className="row">
                  <span className="tag" data-status={l.status}>{STATUS_TEXT[l.status]}</span>
                  <span className="small muted">
                    {l.uses} of {l.max_uses} {l.max_uses === 1 ? "use" : "uses"} · expires {new Date(l.expires_at).toLocaleDateString()}
                  </span>
                </div>
                {l.status === "active" && (
                  <div className="row">
                    <code className="small" style={{ overflowWrap: "anywhere" }}>{url}</code>
                    <CopyButton text={url} label={label} />
                    <button type="button" className="btn btn-sm" onClick={() => revoke(l)} aria-label={`Revoke ${label}`}>Revoke</button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

/** Private (invite only) or public (listed in the directory; people ask to join and an admin approves). */
export function GroupVisibilityForm({ groupId, initial }: { groupId: string; initial: GroupVisibility }) {
  const [v, setV] = useState<GroupVisibility>(initial);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  async function save(next: GroupVisibility) {
    const before = v;
    setV(next);
    try {
      await groups.update(groupId, { visibility: next });
      setMsg({ ok: true, text: next === "public" ? "The group is now listed in the public directory." : "The group is now private: only people you invite can join." });
    } catch (err) {
      setV(before);
      setMsg({ ok: false, text: errText(err, "Could not change who can find the group") });
    }
  }
  return (
    <fieldset className="stack" style={{ border: 0, padding: 0, margin: 0 }}>
      <legend><h3 style={{ margin: 0 }}>Who can find this group</h3></legend>
      <label className="check"><input type="radio" name={`vis-${groupId}`} checked={v === "private"} onChange={() => save("private")} />
        <span>Private: not listed; people join with an invite or an invite link</span></label>
      <label className="check"><input type="radio" name={`vis-${groupId}`} checked={v === "public"} onChange={() => save("public")} />
        <span>Public: listed in the group directory and search; people ask to join and an admin approves</span></label>
      {v === "public" && (
        <div className="row">
          <span className="small muted">Directory link:</span>
          <code className="small" style={{ overflowWrap: "anywhere" }}>{groupJoinLink(groupId)}</code>
          <CopyButton text={groupJoinLink(groupId)} label="directory link" />
        </div>
      )}
      {msg && <p role={msg.ok ? "status" : "alert"} className={msg.ok ? "small" : "small alert-error"}>{msg.text}</p>}
    </fieldset>
  );
}
