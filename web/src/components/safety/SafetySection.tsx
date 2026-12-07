"use client";
import { useState } from "react";
import Link from "next/link";
import { ConfirmButton } from "@/components/Confirm";
import { Glyph } from "@/components/Glyph";
import { timeAgo } from "@/components/ui";
import { useApi } from "@/lib/useApi";
import { http } from "@/lib/api/http";
import {
  ALLOW_OPTIONS, DURATIONS, safety, type ContactAllow, type ContactOutside, type ContactPrefs, type MuteDuration, type Person,
} from "@/lib/api/safety";

/** Settings card: tools that protect you without removing anyone's speech. */
export function SafetySection() {
  return (
    <section id="safety" className="card stack" aria-labelledby="safety-h">
      <h2 id="safety-h" className="gh"><Glyph k="protect" />Safety</h2>
      <p className="small muted">These tools change only what you see and who can reach you. Nobody is told when you mute
        or restrict them, and nothing they post is taken down for anyone else.</p>
      <PeopleList title="Blocked people" empty="You haven't blocked anyone." load={safety.blocks} remove={safety.unblock}
        action="Unblock" question={(n) => `Unblock ${n}? They will be able to see you and contact you again.`} />
      <PeopleList title="Muted people" empty="You haven't muted anyone." load={safety.mutes} remove={safety.unmute}
        action="Unmute" note="Their posts and messages are hidden from you." />
      <PeopleList title="Restricted people" empty="You haven't restricted anyone." load={safety.restricts} remove={safety.unrestrict}
        action="Remove" note="Their connect requests go quietly to your filtered requests. They can still see your public posts." />
      <MutedWords />
      <ContactPrefsForm />
      <FilteredRequests />
      <p className="small muted" style={{ margin: 0 }}>Has a moderator acted on your account? See <Link href="/account-status">account status</Link>.</p>
    </section>
  );
}

function PeopleList({ title, empty, load, remove, action, note, question }: {
  title: string; empty: string; load: () => Promise<Person[]>; remove: (id: string) => Promise<unknown>;
  action: string; note?: string; question?: (name: string) => string;
}) {
  const list = useApi(load);
  const [msg, setMsg] = useState<string | null>(null);
  const hid = `safety-${title.toLowerCase().replace(/\s+/g, "-")}`;
  async function drop(p: Person) {
    await remove(p.user_id);
    list.setData((list.data ?? []).filter((x) => x.user_id !== p.user_id));
    setMsg(`${action} done for ${p.display_name}.`);
  }
  return (
    <div className="stack" aria-labelledby={hid}>
      <h3 id={hid} style={{ margin: 0 }}>{title}</h3>
      {note && <p className="small muted" style={{ margin: 0 }}>{note}</p>}
      {list.error && <p role="alert" className="alert alert-error">{list.error}</p>}
      {list.data && list.data.length === 0 && <p className="small muted" style={{ margin: 0 }}>{empty}</p>}
      {list.data && list.data.length > 0 && (
        <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {list.data.map((p) => (
            <li key={p.user_id} className="spread">
              <span>{p.display_name}</span>
              {question
                ? <ConfirmButton label={action} question={question(p.display_name)} yesLabel={action} danger={false} onConfirm={() => drop(p)} />
                : <button type="button" className="btn btn-sm" onClick={() => void drop(p)} aria-label={`${action} ${p.display_name}`}>{action}</button>}
            </li>
          ))}
        </ul>
      )}
      <p role="status" className="small muted" style={{ margin: 0 }}>{msg}</p>
    </div>
  );
}

function expiry(iso: string | null): string {
  if (!iso) return "until you remove it";
  return `until ${new Date(iso).toLocaleDateString()}`;
}

function MutedWords() {
  const words = useApi(() => safety.mutedWords());
  const [phrase, setPhrase] = useState("");
  const [duration, setDuration] = useState<MuteDuration>("forever");
  const [msg, setMsg] = useState<string | null>(null);
  async function add(e: React.FormEvent) {
    e.preventDefault();
    if (!phrase.trim()) return;
    try {
      const w = await safety.addMutedWord(phrase, duration);
      words.setData([...(words.data ?? []).filter((x) => x.phrase !== w.phrase), w]);
      setPhrase("");
      setMsg(`Posts with "${w.phrase}" are hidden from you ${expiry(w.expires_at)}.`);
    } catch (err) {
      setMsg(err instanceof Error ? err.message : "Could not add that word.");
    }
  }
  async function remove(id: string, p: string) {
    await safety.removeMutedWord(id);
    words.setData((words.data ?? []).filter((w) => w.id !== id));
    setMsg(`"${p}" is no longer muted.`);
  }
  return (
    <div className="stack" aria-labelledby="safety-words-h">
      <h3 id="safety-words-h" style={{ margin: 0 }}>Muted words</h3>
      <p className="small muted" style={{ margin: 0 }}>Posts in your feed that contain these words or phrases are hidden from you.</p>
      {words.data && words.data.length > 0 && (
        <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {words.data.map((w) => (
            <li key={w.id} className="spread">
              <span>{w.phrase} <span className="small muted">({expiry(w.expires_at)})</span></span>
              <button type="button" className="btn btn-sm" aria-label={`Unmute word ${w.phrase}`} onClick={() => void remove(w.id, w.phrase)}>Remove</button>
            </li>
          ))}
        </ul>
      )}
      <form className="row" onSubmit={add} aria-label="Add a muted word">
        <div className="field">
          <label htmlFor="mw-phrase">Word or phrase</label>
          <input id="mw-phrase" value={phrase} maxLength={100} onChange={(e) => setPhrase(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="mw-duration">For how long</label>
          <select id="mw-duration" value={duration} onChange={(e) => setDuration(e.target.value as MuteDuration)}>
            {DURATIONS.map((d) => <option key={d.value} value={d.value}>{d.label}</option>)}
          </select>
        </div>
        <button type="submit" className="btn btn-sm btn-primary" disabled={!phrase.trim()}>Mute word</button>
      </form>
      <p role="status" className="small muted" style={{ margin: 0 }}>{msg}</p>
    </div>
  );
}

function ContactPrefsForm() {
  const prefs = useApi(() => safety.contactPrefs());
  const [msg, setMsg] = useState<string | null>(null);
  async function save(next: Partial<ContactPrefs>) {
    const cur = prefs.data;
    if (!cur) return;
    const out = await safety.setContactPrefs((next.allow ?? cur.allow) as ContactAllow, (next.outside ?? cur.outside) as ContactOutside);
    prefs.setData(out);
    setMsg("Saved.");
  }
  const p = prefs.data;
  return (
    <fieldset className="stack" style={{ border: 0, padding: 0, margin: 0 }} disabled={!p}>
      <legend><h3 style={{ margin: 0 }}>Who can send me connect requests</h3></legend>
      {prefs.error && <p role="alert" className="alert alert-error">{prefs.error}</p>}
      {ALLOW_OPTIONS.map((o) => (
        <label key={o.value} className="check">
          <input type="radio" name="contact-allow" value={o.value} checked={p?.allow === o.value} onChange={() => void save({ allow: o.value })} />
          {o.label}
        </label>
      ))}
      {p?.limited && (
        <p className="small muted" style={{ margin: 0 }}>Some members can only send you a request when you share a group with them, whatever you choose here.</p>
      )}
      <div className="field">
        <label htmlFor="contact-outside">Requests from anyone else</label>
        <select id="contact-outside" value={p?.outside ?? "filter"} onChange={(e) => void save({ outside: e.target.value as ContactOutside })}>
          <option value="filter">Put them in my filtered requests</option>
          <option value="refuse">Don&apos;t let them send one</option>
        </select>
      </div>
      <p role="status" className="small muted" style={{ margin: 0 }}>{msg}</p>
    </fieldset>
  );
}

function FilteredRequests() {
  const [open, setOpen] = useState(false);
  const list = useApi(() => safety.filteredRequests());
  const [msg, setMsg] = useState<string | null>(null);
  const count = list.data?.length ?? 0;
  async function act(id: string, action: "accept" | "decline") {
    try {
      await http.post(`/requests/${encodeURIComponent(id)}/${action}`);
      list.setData((list.data ?? []).filter((r) => r.id !== id));
      setMsg(action === "accept" ? "Accepted. Your intro chat is open." : "Declined.");
    } catch (err) {
      setMsg(err instanceof Error ? err.message : "That didn't work. Try again.");
    }
  }
  return (
    <div className="stack">
      <button type="button" className="btn btn-sm btn-ghost" aria-expanded={open} aria-controls="filtered-requests" onClick={() => setOpen((o) => !o)}>
        Filtered requests{list.data ? ` (${count})` : ""}
      </button>
      {open && (
        <div id="filtered-requests" className="stack">
          <p className="small muted" style={{ margin: 0 }}>Requests from people outside your choice above, or people you restricted. No one was notified.</p>
          {count === 0 && <p className="small muted" style={{ margin: 0 }}>No filtered requests.</p>}
          <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {(list.data ?? []).map((r) => (
              <li key={r.id} className="card stack">
                <span className="small muted">{timeAgo(r.created_at)}</span>
                {r.note && <span>{r.note}</span>}
                <div className="row">
                  <Link className="btn btn-sm" href={`/profile/${encodeURIComponent(r.from_user_id)}`}>View profile</Link>
                  <button type="button" className="btn btn-sm btn-primary" onClick={() => void act(r.id, "accept")}>Accept</button>
                  <button type="button" className="btn btn-sm" onClick={() => void act(r.id, "decline")}>Decline</button>
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
      <p role="status" className="small muted" style={{ margin: 0 }}>{msg}</p>
    </div>
  );
}
