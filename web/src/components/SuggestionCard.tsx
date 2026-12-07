"use client";
import Link from "next/link";
import { useState } from "react";
import type { Suggestion } from "@/lib/api/matching";
import { Avatar, Tags } from "./ui";

export function SuggestionCard({ s, onSave, onSkip, onConnect }: {
  s: Suggestion;
  onSave: (s: Suggestion) => void;
  onSkip: (s: Suggestion) => void;
  onConnect: (s: Suggestion, note: string) => void;
}) {
  const [composing, setComposing] = useState(false);
  const [note, setNote] = useState("");
  const noteId = `note-${s.user_id}`;
  return (
    <article className="card sg" aria-labelledby={`sg-${s.user_id}`}>
      <div className="sg-head">
        <Avatar name={s.display_name} />
        <div>
          <h3 id={`sg-${s.user_id}`}>
            <Link href={`/profile/${encodeURIComponent(s.user_id)}`}>{s.display_name}</Link>
          </h3>
          <span className="small muted">{s.headline}</span>
        </div>
      </div>
      <div className="sg-meta">
        <Tags items={s.fields} label="Fields" />
        {s.cross_field && <span className="tag tag-accent">Cross-field</span>}
      </div>
      <p className="why"><span className="sr-only">Why you match: </span>{s.why}</p>
      {composing ? (
        <form className="stack sg-acts" onSubmit={(e) => { e.preventDefault(); onConnect(s, note); }}>
          <div className="field">
            <label htmlFor={noteId}>Short note</label>
            <textarea id={noteId} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Say why you want to connect" />
          </div>
          <div className="row">
            <button type="submit" className="btn btn-primary btn-sm">Send request</button>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => setComposing(false)}>Cancel</button>
          </div>
        </form>
      ) : (
        <div className="row sg-acts">
          <button type="button" className="btn btn-primary btn-sm" onClick={() => setComposing(true)}>Connect</button>
          <button type="button" className="btn btn-sm" onClick={() => onSave(s)}>Save</button>
          <button type="button" className="btn btn-sm btn-ghost" onClick={() => onSkip(s)}>Skip</button>
        </div>
      )}
    </article>
  );
}
