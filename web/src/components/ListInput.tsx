"use client";
import { useState } from "react";

/** Comma- or Enter-separated list editor with removable chips. */
export function ListInput({ id, label, hint, value, onChange, max = 30 }: {
  id: string; label: string; hint?: string; value: string[]; onChange: (v: string[]) => void; max?: number;
}) {
  const [draft, setDraft] = useState("");
  function add(raw: string) {
    const parts = raw.split(",").map((s) => s.trim()).filter(Boolean);
    const next = [...value];
    for (const p of parts) if (!next.some((x) => x.toLowerCase() === p.toLowerCase())) next.push(p);
    onChange(next.slice(0, max));
    setDraft("");
  }
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {hint && <span className="hint" id={`${id}-hint`}>{hint}</span>}
      <input
        id={id} type="text" value={draft} aria-describedby={hint ? `${id}-hint` : undefined}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(draft); } }}
        onBlur={() => draft && add(draft)}
        placeholder="Type and press Enter"
      />
      {value.length > 0 && (
        <ul className="row" aria-label={`${label} added`} style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {value.map((v) => (
            <li key={v} className="tag">
              {v}{" "}
              <button type="button" className="btn-ghost" style={{ border: 0, background: "none", cursor: "pointer", color: "inherit" }}
                aria-label={`Remove ${v}`} onClick={() => onChange(value.filter((x) => x !== v))}>×</button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
