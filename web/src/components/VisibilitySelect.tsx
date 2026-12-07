"use client";
import { VISIBILITY_LEVELS, type Visibility } from "@/lib/api/types";

export function VisibilitySelect({ id, label, value, onChange }: {
  id: string; label: string; value: Visibility; onChange: (v: Visibility) => void;
}) {
  return (
    <div className="spread">
      <label htmlFor={id}>{label}</label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value as Visibility)} style={{ width: "auto" }}>
        {VISIBILITY_LEVELS.map((l) => <option key={l.value} value={l.value}>{l.label}</option>)}
      </select>
    </div>
  );
}
