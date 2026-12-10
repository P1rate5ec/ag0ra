"use client";
import Link from "next/link";
import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import { groups, requests } from "@/lib/api";
import type { AiPolicy } from "@/lib/api/groups";
import type { Connection } from "@/lib/api/requests";
import { useQuery } from "@/lib/useApi";
import { invalidate } from "@/lib/queryCache";
import { Async, Avatar, PageHeader } from "@/components/ui";
import { channelUrl, dmUrl } from "@/lib/chatLinks";
import { config } from "@/lib/config";
import { Glyph } from "@/components/Glyph";
import { GroupInvitations, JoinGroupForm } from "@/components/GroupMembership";
import { MyMembershipStates } from "@/components/groups/MembershipState";
import { AiPolicyOptIns } from "@/components/AiPolicyOptIns";
import { ChatPrivacyNote } from "@/components/ChatPrivacyNote";
import { ChatList } from "@/components/ChatList";
import { useFeatures } from "@/lib/useFeatures";
import { isEnabled } from "@/lib/release";

export default function ChatsPage() {
  return <Suspense fallback={<p className="muted" role="status">Loading…</p>}><Chats /></Suspense>;
}

function Chats() {
  const focus = useSearchParams()?.get("c") ?? null;
  const gs = useQuery(["groups", "mine"], () => groups.mine());
  const dms = useQuery(["connections"], () => requests.connections());
  const [creating, setCreating] = useState(false);
  const agentsOn = isEnabled(useFeatures().data, "agents");
  return (
    <>
      <PageHeader title="Chats & groups" subtitle="Your recent conversations. They open in the Agora chat app."
        actions={<div className="row">
          <button type="button" className="btn btn-primary" onClick={() => setCreating((v) => !v)} aria-expanded={creating}>New group</button>
          <Link className="btn" href="/groups/explore">Find a group</Link>
          <a className="btn" href={config.chatUrl} target="_blank" rel="noreferrer">Open chat app</a>
        </div>} />
      <ChatPrivacyNote />
      <ChatList focus={focus} />
      {creating && <NewGroupForm connections={dms.data ?? []} agentsOn={agentsOn} onCreated={() => { setCreating(false); invalidate(["groups"]); }} />}
      <GroupInvitations onJoined={() => invalidate(["groups"])} />
      <MyMembershipStates />
      <section aria-labelledby="groups-h">
        <h2 id="groups-h" className="gh" style={{ marginTop: 24 }}><Glyph k="group" />Groups</h2>
        <Async state={gs} empty={(d) => d.length === 0}>
          {(items) => items.map((g) => (
            <article key={g.id} className="card spread">
              <div>
                <h3 style={{ margin: 0 }}><Link href={`/chats/${encodeURIComponent(g.id)}`}>{g.name}</Link></h3>
                <span className="small muted">{g.member_count} {g.member_count === 1 ? "member" : "members"}{!agentsOn ? "" : g.ai_policy === "post" ? " · AI agents may post" : g.ai_policy === "read" ? " · AI agents read only" : " · Humans only"}</span>
              </div>
              {g.chat_channel_id && <a className="btn btn-sm" href={channelUrl(g.chat_channel_id)} target="_blank" rel="noreferrer">Open in chat<span className="sr-only"> ({g.name})</span></a>}
            </article>
          ))}
        </Async>
      </section>
      <section aria-labelledby="dms-h" style={{ marginTop: 24 }}>
        <h2 id="dms-h" className="gh"><Glyph k="person" />People you can message</h2>
        <p className="small muted">DMs open only with people who accepted your connect request. Like group chat, they are not end-to-end encrypted.</p>
        <Async state={dms} empty={(d) => d.length === 0}>
          {(items) => items.map((c) => (
            <article key={c.user_id} className="card spread">
              <div className="row"><Avatar name={c.display_name} /><Link href={`/profile/${encodeURIComponent(c.user_id)}`}>{c.display_name}</Link></div>
              <a className="btn btn-sm" href={dmUrl(c.conversation_id)} target="_blank" rel="noreferrer">Message<span className="sr-only"> {c.display_name}</span></a>
            </article>
          ))}
        </Async>
      </section>
      <JoinGroupForm />
    </>
  );
}

function NewGroupForm({ connections, agentsOn, onCreated }: { connections: Connection[]; agentsOn: boolean; onCreated: () => void }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [policy, setPolicy] = useState<AiPolicy>("humans_only");
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await groups.create({ name: name.trim(), description: description.trim(), ai_policy: policy, member_ids: picked });
      onCreated();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the group");
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="card stack" onSubmit={submit} aria-labelledby="new-group-h" style={{ marginBottom: 16 }}>
      <h2 id="new-group-h" className="gh"><Glyph k="new" />New group</h2>
      <div className="field">
        <label htmlFor="ng-name">Group name</label>
        <input id="ng-name" type="text" required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor="ng-desc">What is it for?</label>
        <textarea id="ng-desc" maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)} />
      </div>
      <fieldset className="stack">
        <legend>Add people you are connected with</legend>
        {connections.length === 0 ? <p className="small muted">No connections yet. You can invite people later.</p>
          : connections.map((c) => (
            <label key={c.user_id} className="check">
              <input type="checkbox" checked={picked.includes(c.user_id)}
                onChange={(e) => setPicked(e.target.checked ? [...picked, c.user_id] : picked.filter((x) => x !== c.user_id))} />
              <span>{c.display_name}</span>
            </label>
          ))}
      </fieldset>
      {agentsOn && <AiPolicyOptIns idPrefix="ng-ai" value={policy} onChange={setPolicy} />}
      {error && <p role="alert" className="alert alert-error">{error}</p>}
      <div className="row"><button className="btn btn-primary btn-sm" type="submit" disabled={busy || !name.trim()}>{busy ? "Creating…" : "Create group"}</button></div>
    </form>
  );
}
