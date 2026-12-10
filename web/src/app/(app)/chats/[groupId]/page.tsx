"use client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { agents, bots, groups } from "@/lib/api";
import type { AiPolicy } from "@/lib/api/groups";
import { useApi, useQuery } from "@/lib/useApi";
import { AiLabel, Async, Avatar, PageHeader, StatusTag } from "@/components/ui";
import { channelUrl } from "@/lib/chatLinks";
import { SecondOpinionButton } from "@/components/SecondOpinion";
import { GroupAdminPanel } from "@/components/GroupMembership";
import { AiPolicyOptIns } from "@/components/AiPolicyOptIns";
import { ChatPrivacyNote } from "@/components/ChatPrivacyNote";
import { BotDmButton } from "@/components/BotDmButton";
import { WhenEnabled } from "@/components/WhenEnabled";
import { useFeatures } from "@/lib/useFeatures";
import { isEnabled } from "@/lib/release";

export default function GroupPage() {
  const { groupId } = useParams<{ groupId: string }>();
  const g = useQuery(["groups", groupId], () => groups.get(groupId));
  const members = useQuery(["groups", groupId, "members"], () => groups.members(groupId));
  const features = useFeatures();
  const agentsOn = isEnabled(features.data, "agents");

  return (
    <Async state={g}>
      {(group) => (
        <>
          <PageHeader title={group.name} subtitle={group.description}
            actions={<div className="row">
              <WhenEnabled module="secondopinion"><SecondOpinionButton contextKind="group" contextId={group.id} groupId={group.id} /></WhenEnabled>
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
            <WhenEnabled module="bots"><BotsSection groupId={group.id} /></WhenEnabled>
          </div>
          {group.my_role === "admin" && <GroupAdminPanel groupId={group.id} members={members.data ?? []} onChange={members.reload} visibility={group.visibility ?? "private"} />}
          {/* AI agents in groups are the agents module: no AI policy to set while it is off. */}
          {agentsOn && <AiPolicyForm groupId={group.id} initial={group.ai_policy} canEdit={group.my_role === "admin"} />}
        </>
      )}
    </Async>
  );
}

/** Bots installed in the group (the bots module; mounted only while it is on). */
function BotsSection({ groupId }: { groupId: string }) {
  const bs = useQuery(["bots", groupId], () => bots.forGroup(groupId));
  return (
    <section className="card" aria-labelledby="bots-h">
      <h2 id="bots-h">Bots</h2>
      <Async state={bs} empty={(d) => d.length === 0}>
        {(list) => (
          <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {list.map((b) => (
              <li key={b.id}>
                <div className="row"><strong>{b.name}</strong><span className="tag">{b.label}</span>{b.status !== "active" ? <StatusTag status={b.status} /> : <BotDmButton botId={b.id} botName={b.name} />}</div>
                <span className="small muted">{b.description}</span>
              </li>
            ))}
          </ul>
        )}
      </Async>
    </section>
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
      {initial !== "humans_only" && <AiConsentPrompt />}
      {canEdit ? <div className="row"><button className="btn btn-primary btn-sm" type="submit">Save policy</button></div>
        : <p className="small muted">Only group admins can change this.</p>}
      {msg && <p role="status" className="small muted">{msg}</p>}
    </form>
  );
}

/** Review safety #5: joining a group that allows AI is not consent. AI reads a member's messages only after they
 * turn AI features on themselves, so members who have not are told here and pointed to the switch. */
function AiConsentPrompt() {
  const st = useApi(() => agents.settings(), []);  // not cached: reflects a change made in Settings
  if (st.loading || st.error || !st.data || st.data.ai_opt_in) return null;
  return (
    <p className="small muted" data-testid="ai-consent-prompt">
      AI in this group does not read your messages, because you have not turned AI features on.{" "}
      <Link href="/settings#ai">Turn AI features on in Settings</Link> if you want it to.
    </p>
  );
}
