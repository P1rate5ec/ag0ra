"use client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { bots, groups } from "@/lib/api";
import type { AiPolicy } from "@/lib/api/groups";
import { useApi } from "@/lib/useApi";
import { AiLabel, Async, Avatar, PageHeader, StatusTag } from "@/components/ui";
import { channelUrl } from "@/lib/chatLinks";
import { SecondOpinionButton } from "@/components/SecondOpinion";
import { GroupAdminPanel } from "@/components/GroupMembership";
import { AiPolicyOptIns } from "@/components/AiPolicyOptIns";
import { ChatPrivacyNote } from "@/components/ChatPrivacyNote";

export default function GroupPage() {
  const { groupId } = useParams<{ groupId: string }>();
  const g = useApi(() => groups.get(groupId), [groupId]);
  const members = useApi(() => groups.members(groupId), [groupId]);
  const bs = useApi(() => bots.forGroup(groupId), [groupId]);

  return (
    <Async state={g}>
      {(group) => (
        <>
          <PageHeader title={group.name} subtitle={group.description}
            actions={<div className="row">
              <SecondOpinionButton contextKind="group" contextId={group.id} groupId={group.id} />
              {group.chat_channel_id && <a className="btn btn-primary" href={channelUrl(group.chat_channel_id)} target="_blank" rel="noreferrer">Open in chat</a>}
            </div>} />
          <ChatPrivacyNote />
          <div className="grid">
            <section className="card" aria-labelledby="members-h">
              <h2 id="members-h">Members</h2>
              <Async state={members} empty={(d) => d.length === 0}>
                {(ms) => (
                  <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
                    {ms.map((m) => (
                      <li key={m.user_id} className="row">
                        <Avatar name={m.display_name} />
                        {m.is_agent ? <span>{m.display_name}</span> : <Link href={`/profile/${encodeURIComponent(m.user_id)}`}>{m.display_name}</Link>}
                        {m.is_agent && <AiLabel />}
                        {m.role !== "member" && <span className="tag">{m.role}</span>}
                      </li>
                    ))}
                  </ul>
                )}
              </Async>
            </section>
            <section className="card" aria-labelledby="bots-h">
              <h2 id="bots-h">Bots</h2>
              <Async state={bs} empty={(d) => d.length === 0}>
                {(list) => (
                  <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
                    {list.map((b) => (
                      <li key={b.id}>
                        <div className="row"><strong>{b.name}</strong><span className="tag">{b.label}</span>{b.status !== "active" && <StatusTag status={b.status} />}</div>
                        <span className="small muted">{b.description}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </Async>
            </section>
          </div>
          {group.my_role === "admin" && <GroupAdminPanel groupId={group.id} members={members.data ?? []} onChange={members.reload} />}
          <AiPolicyForm groupId={group.id} initial={group.ai_policy} canEdit={group.my_role === "admin"} />
        </>
      )}
    </Async>
  );
}

function AiPolicyForm({ groupId, initial, canEdit }: { groupId: string; initial: AiPolicy; canEdit: boolean }) {
  const [p, setP] = useState<AiPolicy>(initial);
  const [msg, setMsg] = useState<string | null>(null);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    try {
      await groups.setAiPolicy(groupId, p);
      setMsg("AI policy saved.");
    } catch (err) {
      setMsg(err instanceof Error ? err.message : "Could not save");
    }
  }
  return (
    <form className="card stack" style={{ marginTop: 16 }} onSubmit={save} aria-labelledby="ai-h">
      <h2 id="ai-h">AI policy</h2>
      <p className="small muted">AI agents are always labelled and never act for a person without approval.</p>
      <AiPolicyOptIns idPrefix="ai" value={p} onChange={setP} disabled={!canEdit} />
      {canEdit ? <div className="row"><button className="btn btn-primary btn-sm" type="submit">Save policy</button></div>
        : <p className="small muted">Only group admins can change this.</p>}
      {msg && <p role="status" className="small muted">{msg}</p>}
    </form>
  );
}
