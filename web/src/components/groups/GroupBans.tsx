"use client";
// Admin: remove or ban a member, and lift bans (third-pass N14: the group remembers removals and bans).
import { useState, type FormEvent } from "react";
import { groups, type GroupMember } from "@/lib/api/groups";
import { useApi } from "@/lib/useApi";

function errText(e: unknown, fallback: string): string {
  return e instanceof Error ? e.message : fallback;
}

export function GroupBans({ groupId, members, onChange }: { groupId: string; members: GroupMember[]; onChange: () => void }) {
  const bans = useApi(() => groups.bans(groupId), [groupId]);
  const [pick, setPick] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const candidates = members.filter((m) => m.role !== "admin");

  async function act(kind: "remove" | "ban", e?: FormEvent) {
    e?.preventDefault();
    if (!pick) return;
    const who = candidates.find((m) => m.user_id === pick)?.display_name ?? "This member";
    try {
      await (kind === "ban" ? groups.ban(groupId, pick) : groups.removeMember(groupId, pick));
      setMsg({ ok: true, text: kind === "ban" ? `${who} is banned and cannot rejoin.` : `${who} was removed. Only an admin can invite them back.` });
      setPick("");
      bans.reload();
      onChange();
    } catch (err) {
      setMsg({ ok: false, text: errText(err, "Could not do that") });
    }
  }
  async function unban(userId: string, name: string) {
    try {
      await groups.unban(groupId, userId);
      setMsg({ ok: true, text: `Ban lifted for ${name}. They can be invited again by an admin.` });
      bans.reload();
    } catch (err) {
      setMsg({ ok: false, text: errText(err, "Could not lift the ban") });
    }
  }

  return (
    <section className="stack" aria-labelledby="bans-h">
      <h3 id="bans-h" style={{ margin: 0 }}>Remove or ban</h3>
      <form className="row" onSubmit={(e) => act("remove", e)} aria-label="Remove or ban a member">
        <label htmlFor={`ban-pick-${groupId}`} className="sr-only">Member</label>
        <select id={`ban-pick-${groupId}`} value={pick} onChange={(e) => setPick(e.target.value)}>
          <option value="">{candidates.length ? "Choose a member" : "No members to remove"}</option>
          {candidates.map((m) => <option key={m.user_id} value={m.user_id}>{m.display_name}</option>)}
        </select>
        <button type="submit" className="btn btn-sm" disabled={!pick}>Remove</button>
        <button type="button" className="btn btn-sm btn-danger" disabled={!pick} onClick={() => act("ban")}>Ban</button>
      </form>
      {bans.error ? (
        <div className="row">
          <p role="alert" className="small alert-error flush">Could not load bans: {bans.error}</p>
          <button type="button" className="btn btn-sm" onClick={bans.reload}>Try again</button>
        </div>
      ) : (bans.data ?? []).length > 0 && (
        <ul className="stack" aria-label="Banned people" style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {bans.data!.map((b) => (
            <li key={b.user_id} className="spread">
              <span><strong>{b.display_name}</strong> <span className="tag">Banned</span></span>
              <button type="button" className="btn btn-sm" onClick={() => unban(b.user_id, b.display_name)} aria-label={`Lift ban for ${b.display_name}`}>Lift ban</button>
            </li>
          ))}
        </ul>
      )}
      {msg && <p role={msg.ok ? "status" : "alert"} className={msg.ok ? "small" : "small alert-error"}>{msg.text}</p>}
    </section>
  );
}
