"use client";
import { useState } from "react";
import { profile, type Profile } from "@/lib/api/profile";
import { ListInput } from "./ListInput";

export function ProfileEditor({ initial, onSaved, onCancel }: {
  initial: Profile; onSaved: (p: Profile) => void; onCancel: () => void;
}) {
  const [p, setP] = useState(initial);
  const [error, setError] = useState<string | null>(null);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    try {
      const { display_name, bio, fields, methods, topics, goals, open_questions, availability, career_stage, timezone } = p;
      onSaved(await profile.update({ display_name, bio, fields, methods, topics, goals, open_questions, availability, career_stage, timezone }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save");
    }
  }
  return (
    <form className="card stack" onSubmit={save} aria-labelledby="edit-h">
      <h1 id="edit-h">Edit profile</h1>
      <div className="field">
        <label htmlFor="pe-name">Display name</label>
        <input id="pe-name" type="text" required maxLength={200} value={p.display_name} onChange={(e) => setP({ ...p, display_name: e.target.value })} />
      </div>
      <div className="field">
        <label htmlFor="pe-bio">Bio</label>
        <textarea id="pe-bio" maxLength={3000} value={p.bio} onChange={(e) => setP({ ...p, bio: e.target.value })} />
      </div>
      <ListInput id="pe-fields" label="Fields" value={p.fields} onChange={(v) => setP({ ...p, fields: v })} />
      <ListInput id="pe-methods" label="Methods" value={p.methods} onChange={(v) => setP({ ...p, methods: v })} />
      <ListInput id="pe-topics" label="Topics" value={p.topics} onChange={(v) => setP({ ...p, topics: v })} />
      <ListInput id="pe-questions" label="Open questions" max={10} value={p.open_questions} onChange={(v) => setP({ ...p, open_questions: v })} />
      <div className="field">
        <label htmlFor="pe-avail">Availability</label>
        <input id="pe-avail" type="text" maxLength={500} value={p.availability ?? ""} onChange={(e) => setP({ ...p, availability: e.target.value })} />
      </div>
      <p className="small muted">Change who sees each field in Settings → Privacy.</p>
      {error && <p role="alert" className="alert alert-error">{error}</p>}
      <div className="row">
        <button type="submit" className="btn btn-primary">Save</button>
        <button type="button" className="btn btn-ghost" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}
