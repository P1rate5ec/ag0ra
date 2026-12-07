"use client";
// Field and tool-bundle picker for the workspace create form (registry field type "installs").
// Reads GET /workspaces/catalog?installs=true (infra/workspace-installs/catalog.json, trimmed by the API) and keeps
// the choice in one hidden input as JSON; collectValues/buildBody spread it into the create body as
// fields, bundles, tools, with_optional and tiers.
import { useMemo, useState } from "react";
import { tools as api } from "@/lib/api/tools";
import { useApi } from "@/lib/useApi";

export const INSTALLS_CATALOG_PATH = "/workspaces/catalog?installs=true";

export interface InstallBundle {
  id: string; label: string; summary?: string; field: string; fields?: string[]; caveat?: string | null;
  requires?: Record<string, string> | null; tools: string[]; optional?: string[];
}
export interface InstallTool { name?: string; tier?: string; licence?: string; what?: string; privacy_warning?: string; disk_gb?: number }
export interface InstallsCatalog {
  fields: string[]; base_fields: string[]; bundles: InstallBundle[]; tools: Record<string, InstallTool>;
  tiers: string[]; recommended: string[]; note?: string;
}
export interface InstallsChoice { fields: string[]; bundles: string[]; tools: string[]; with_optional: boolean; tiers: string[] }

const label = (s: string) => s.replace(/-/g, " ");

/** Bundles shown for the chosen fields: those fields plus the general, AI, data and writing bundles. */
export function visibleBundles(cat: InstallsCatalog, fields: string[], all = false): InstallBundle[] {
  if (all || fields.length === 0) return cat.bundles;
  const want = new Set([...fields, ...cat.base_fields]);
  return cat.bundles.filter((b) => (b.fields ?? [b.field]).some((f) => want.has(f)));
}

/** The body fragment sent with the create request (optional tools only for ticked bundles). */
export function choiceOf(fields: string[], bundles: Set<string>, picked: Record<string, Set<string>>, withOptional: boolean, tiers: Set<string>): InstallsChoice {
  const b = [...bundles];
  const t = b.flatMap((id) => [...(picked[id] ?? [])]);
  return { fields, bundles: b, tools: [...new Set(t)], with_optional: withOptional, tiers: ["open", ...[...tiers].filter((x) => x !== "open")] };
}

function toggle<T>(set: Set<T>, v: T): Set<T> {
  const n = new Set(set);
  if (n.has(v)) n.delete(v);
  else n.add(v);
  return n;
}

function ToolName({ id, t }: { id: string; t?: InstallTool }) {
  return (
    <span title={[t?.what, t?.licence && `Licence: ${t.licence}`, t?.privacy_warning].filter(Boolean).join("\n")}>
      {t?.name ?? id}
      {t?.tier && t.tier !== "open" && <> <span className="tag">{t.tier}</span></>}
    </span>
  );
}

function BundleCard({ b, cat, on, picked, onToggle, onPick }: {
  b: InstallBundle; cat: InstallsCatalog; on: boolean; picked: Set<string>; onToggle: () => void; onPick: (tool: string) => void;
}) {
  const allOptional = b.tools.length === 0;
  return (
    <div className="card stack" data-bundle={b.id}>
      <label className="check">
        <input type="checkbox" checked={on} onChange={onToggle} aria-label={`Bundle ${b.label}`} />
        <span>
          <strong>{b.label}</strong>{" "}
          <span className="tag">{label(b.field)}</span>
          {b.requires?.gpu && <> <span className="tag tag-accent">needs a GPU</span></>}
          {b.summary && <span className="small muted" style={{ display: "block" }}>{b.summary}</span>}
        </span>
      </label>
      {on && b.caveat && <p className="notice" role="note">{b.caveat}</p>}
      {b.tools.length > 0 && (
        <div className="row small">
          <span className="muted">Installs:</span>
          {b.tools.map((id) => <span key={id} className="tag"><ToolName id={id} t={cat.tools[id]} /></span>)}
        </div>
      )}
      {on && (b.optional?.length ?? 0) > 0 && (
        <fieldset className="stack small" style={{ border: "none", padding: 0, margin: 0 }}>
          <legend className="muted">{allOptional ? "Every tool here is optional: tick the ones you want." : "Optional, tick to add:"}</legend>
          <div className="row">
            {b.optional!.map((id) => (
              <label key={id} className="check">
                <input type="checkbox" checked={picked.has(id)} onChange={() => onPick(id)} aria-label={`${b.label}: ${cat.tools[id]?.name ?? id}`} />
                <ToolName id={id} t={cat.tools[id]} />
              </label>
            ))}
          </div>
        </fieldset>
      )}
    </div>
  );
}

export function InstallsPicker({ name, id }: { name: string; id: string }) {
  const state = useApi(() => api.get(INSTALLS_CATALOG_PATH), []);
  const cat = (state.data as { installs?: InstallsCatalog | null } | null)?.installs ?? null;
  const [fields, setFields] = useState<string[]>([]);
  const [showAll, setShowAll] = useState(false);
  const [bundles, setBundles] = useState<Set<string>>(new Set());
  const [picked, setPicked] = useState<Record<string, Set<string>>>({});
  const [withOptional, setWithOptional] = useState(false);
  const [tiers, setTiers] = useState<Set<string>>(new Set());
  const shown = useMemo(() => (cat ? visibleBundles(cat, fields, showAll) : []), [cat, fields, showAll]);
  const choice = choiceOf(fields, bundles, picked, withOptional, tiers);
  const value = fields.length || bundles.size ? JSON.stringify(choice) : "";

  if (state.loading) return <p className="small muted">Loading tool bundles…</p>;
  if (!cat) return <p className="small muted">Tool bundles are not available on this server. You can still install tools later with agora-install.</p>;
  return (
    <div className="stack" id={id}>
      <input type="hidden" name={name} value={value} />
      {cat.note && <p className="notice" role="note">{cat.note}</p>}
      <fieldset className="stack" style={{ border: "none", padding: 0, margin: 0 }}>
        <legend className="small">Your group&apos;s fields (bundles for general use, AI, data and writing are always listed)</legend>
        <div className="row">
          {cat.fields.filter((f) => !cat.base_fields.includes(f)).map((f) => (
            <label key={f} className="check small">
              <input type="checkbox" checked={fields.includes(f)} aria-label={`Field ${label(f)}`}
                onChange={() => setFields((cur) => (cur.includes(f) ? cur.filter((x) => x !== f) : [...cur, f]))} />
              {label(f)}
            </label>
          ))}
        </div>
        <label className="check small">
          <input type="checkbox" checked={showAll} onChange={() => setShowAll((v) => !v)} /> Show bundles for every field
        </label>
      </fieldset>
      <label className="check">
        <input type="checkbox" checked={bundles.has("recommended")} onChange={() => setBundles((s) => toggle(s, "recommended"))} aria-label="Bundle Recommended default" />
        <span><strong>Recommended default</strong> <span className="small muted">({cat.recommended.join(", ")})</span></span>
      </label>
      <div className="stack">
        {shown.map((b) => (
          <BundleCard key={b.id} b={b} cat={cat} on={bundles.has(b.id)} picked={picked[b.id] ?? new Set()}
            onToggle={() => setBundles((s) => toggle(s, b.id))}
            onPick={(t) => setPicked((p) => ({ ...p, [b.id]: toggle(p[b.id] ?? new Set<string>(), t) }))} />
        ))}
      </div>
      <label className="check small">
        <input type="checkbox" checked={withOptional} onChange={() => setWithOptional((v) => !v)} />
        Install every optional tool of the chosen bundles (large)
      </label>
      <fieldset className="stack small" style={{ border: "none", padding: 0, margin: 0 }}>
        <legend className="muted">Open-source tools only, unless you also allow:</legend>
        <div className="row">
          {cat.tiers.filter((t) => t !== "open").map((t) => (
            <label key={t} className="check">
              <input type="checkbox" checked={tiers.has(t)} onChange={() => setTiers((s) => toggle(s, t))} aria-label={`Allow ${t}`} /> {label(t)}
            </label>
          ))}
        </div>
        {tiers.has("paid") && <span className="hint">Paid tools install the client only; each member signs in or brings their own licence.</span>}
      </fieldset>
    </div>
  );
}
