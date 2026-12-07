"use client";
// Group invitations, join requests and inviting connections (services/agora/modules/groups/router.py).
import { useState, type FormEvent } from "react";
import { groups, requests } from "@/lib/api";
import type { GroupMember } from "@/lib/api/groups";
import { useApi } from "@/lib/useApi";

function errText(e: unknown, fallback: string): string {
  return e instanceof Error ? e.message : fallback;
}

/** Pending invitations to me, with accept / decline. Renders nothing when there are none. */
export function GroupInvitations({ onJoined }: { onJoined: () => void }) {
  const inv = useApi(() => groups.invites(), []);
  const [err, setErr] = useState<string | null>(null);
  if (!inv.data?.length) return null;
  async function answer(id: string, accept: boolean) {
    try {
      await (accept ? groups.acceptInvite(id) : groups.declineInvite(id));
      setErr(null);
      inv.reload();
      if (accept) onJoined();
    } catch (e) {
      setErr(errText(e, "Could not answer the invitation"));
    }
  }
  return (
    <section className="card stack" aria-labelledby="invites-h" style={{ marginBottom: 16 }}>
      <h2 id="invites-h">Invitations</h2>
      {inv.data.map((i) => (
        <div key={i.id} className="spread">
          <span>You are invited to <strong>{i.group_name}</strong></span>
          <div className="row">
            <button type="button" className="btn btn-sm btn-primary" onClick={() => answer(i.id, true)}>Accept<span className="sr-only"> {i.group_name}</span></button>
            <button type="button" className="btn btn-sm" onClick={() => answer(i.id, false)}>Decline<span className="sr-only"> {i.group_name}</span></button>
          </div>
        </div>
      ))}
      {err && <p role="alert" className="alert alert-error">{err}</p>}
    </section>
  );
}

/** Ask to join a group by its id (shared by a member); an admin approves. */
export function JoinGroupForm() {
  const [groupId, setGroupId] = useState("");
  const [note, setNote] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  async function submit(e: FormEvent) {
    e.preventDefault();
    try {
      await groups.requestJoin(groupId.trim(), note.trim());
      setMsg({ ok: true, text: "Request sent. A group admin will answer." });
      setGroupId("");
      setNote("");
    } catch (err) {
      setMsg({ ok: false, text: errText(err, "Could not send the request") });
    }
  }
  return (
    <form className="card stack" onSubmit={submit} aria-labelledby="join-h" style={{ marginTop: 24 }}>
      <h2 id="join-h">Ask to join a group</h2>
      <p className="small muted">A member can share the group&apos;s id with you (on the group&apos;s page).</p>
      <div className="field">
        <label htmlFor="join-id">Group id</label>
        <input id="join-id" required value={groupId} onChange={(e) => setGroupId(e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor="join-note">Note to the admins (optional)</label>
        <textarea id="join-note" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
      </div>
      <div className="row">
        <button className="btn btn-sm btn-primary" type="submit" disabled={!groupId.trim()}>Ask to join</button>
        {msg && <span role={msg.ok ? "status" : "alert"} className={msg.ok ? "small" : "small alert-error"}>{msg.text}</span>}
      </div>
    </form>
  );
}

/** Admin tools on a group page: invite a connection, answer join requests. */
export function GroupAdminPanel({ groupId, members, onChange }: { groupId: string; members: GroupMember[]; onChange: () => void }) {
  const conns = useApi(() => requests.connections(), []);
  const reqs = useApi(() => groups.joinRequests(groupId), [groupId]);
  const [pick, setPick] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const inGroup = new Set(members.map((m) => m.user_id));
  const candidates = (conns.data ?? []).filter((c) => !inGroup.has(c.user_id));
  async function invite(e: FormEvent) {
    e.preventDefault();
    try {
      await groups.invite(groupId, pick);
      setMsg({ ok: true, text: "Invitation sent." });
      setPick("");
    } catch (err) {
      setMsg({ ok: false, text: errText(err, "Could not invite") });
    }
  }
  async function decide(id: string, approve: boolean) {
    try {
      await groups.decideJoin(groupId, id, approve);
      reqs.reload();
      if (approve) onChange();
    } catch (err) {
      setMsg({ ok: false, text: errText(err, "Could not answer the request") });
    }
  }
  return (
    <section className="card stack" style={{ marginTop: 16 }} aria-labelledby="admin-h">
      <h2 id="admin-h">Members: invite and approve</h2>
      <p className="small muted">Group id to share: <code>{groupId}</code></p>
      <form className="row" onSubmit={invite} aria-label="Invite a connection">
        <label htmlFor="invite-pick" className="sr-only">Connection to invite</label>
        <select id="invite-pick" value={pick} onChange={(e) => setPick(e.target.value)} required>
          <option value="">{candidates.length ? "Choose a connection" : "No connections to invite"}</option>
          {candidates.map((c) => <option key={c.user_id} value={c.user_id}>{c.display_name}</option>)}
        </select>
        <button className="btn btn-sm btn-primary" type="submit" disabled={!pick}>Invite</button>
      </form>
      {(reqs.data ?? []).length > 0 && (
        <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }} aria-label="Join requests">
          {reqs.data!.map((r) => (
            <li key={r.id} className="spread">
              <span><strong>{r.display_name}</strong> asks to join{r.note ? `: ${r.note}` : ""}</span>
              <div className="row">
                <button type="button" className="btn btn-sm btn-primary" onClick={() => decide(r.id, true)}>Approve</button>
                <button type="button" className="btn btn-sm" onClick={() => decide(r.id, false)}>Decline</button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {msg && <p role={msg.ok ? "status" : "alert"} className={msg.ok ? "small" : "small alert-error"}>{msg.text}</p>}
    </section>
  );
}
