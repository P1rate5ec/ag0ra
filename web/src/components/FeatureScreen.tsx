"use client";
import { useState, type FormEvent } from "react";
import { probePath, type Feature, type ItemAction, type Section } from "@/lib/features";
import { buildBody, fillBody, fillPath, isFeatureDisabled, toItems, tools, type Item } from "@/lib/api/tools";
import { account, groups } from "@/lib/api";
import { ApiError, isMock } from "@/lib/api/http";
import { collectValues, FieldInput, isRendered } from "./FormFields";
import { useApi } from "@/lib/useApi";
import { PageHeader, EmptyState, StatusTag } from "./ui";
import { SecondOpinionButton } from "./SecondOpinion";
import { AnomalyMatches } from "./AnomalyMatches";

/** Shown in mock mode so nothing looks connected when it is not. */
export function PreviewTag() {
  if (!isMock()) return null;
  return <span className="tag" title="Mock data: this screen is not talking to a backend">Preview: not connected</span>;
}

export function Notices({ items }: { items?: string[] }) {
  if (!items?.length) return null;
  return (
    <div className="stack" style={{ marginBottom: 16 }}>
      {items.map((n) => <p key={n} className="notice" role="note">{n}</p>)}
    </div>
  );
}

export function GroupPicker({ value, onChange }: { value: string; onChange: (id: string) => void }) {
  const state = useApi(() => groups.mine(), []);
  if (state.error) return <p role="alert" className="alert alert-error">Could not load your groups: {state.error}</p>;
  const list = state.data ?? [];
  return (
    <div className="field" style={{ maxWidth: 360, marginBottom: 16 }}>
      <label htmlFor="group-picker">Group</label>
      <select id="group-picker" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{state.loading ? "Loading…" : "Choose a group"}</option>
        {list.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
      </select>
    </div>
  );
}

function fmt(v: unknown): string {
  if (v === null || v === undefined || v === "") return "";
  if (Array.isArray(v)) return v.map(fmt).join(", ");
  if (typeof v === "object") {
    const entries = Object.entries(v as Record<string, unknown>);
    return entries.length ? entries.map(([k, x]) => `${k.replace(/_/g, " ")}: ${fmt(x)}`).join("; ") : "none";
  }
  if (typeof v === "boolean") return v ? "yes" : "no";
  return String(v);
}
function pick(item: Item, keys: string[] | undefined): string {
  for (const k of keys ?? ["title", "name", "id"]) if (fmt(item[k])) return fmt(item[k]);
  return fmt(item.id) || "Untitled";
}

export function CreateForm({ section, vars, onDone }: { section: Section; vars: Record<string, string | undefined>; onDone: () => void }) {
  const c = section.create!;
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    setBusy(true);
    setMsg(null);
    try {
      const { values, note } = await collectValues(c.fields, form);
      const needsMe = c.fields.some((f) => f.type === "admin-key" || JSON.stringify(f.fixed ?? "").includes("{me}"));
      const me = needsMe ? (await account.me()).user_id : undefined;
      const body = buildBody(c.fields, values, { ...vars, me });
      const out = await tools.send(c.method ?? "POST", fillPath(c.path, vars), body);
      setMsg({ ok: true, text: [section.list ? "Saved." : `Done. ${fmtResult(out)}`, note].filter(Boolean).join(" ") });
      form.reset();
      onDone();
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : "Something went wrong" });
    } finally {
      setBusy(false);
    }
  }
  const id = (n: string) => `${c.path}-${n}`.replace(/[^\w-]/g, "_");
  return (
    <form onSubmit={submit} className="stack" aria-label={c.label}>
      {c.fields.filter(isRendered).map((f) => (
        f.type === "checkbox" ? (
          <label key={f.name} className="check"><input type="checkbox" name={f.name} defaultChecked /> {f.label}</label>
        ) : (
          <div key={f.name} className="field">
            <label htmlFor={id(f.name)}>{f.label}{f.required ? " *" : ""}</label>
            <FieldInput f={f} id={id(f.name)} />
            {f.hint && <span className="hint">{f.hint}</span>}
          </div>
        )
      ))}
      <div className="row">
        <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? "Working…" : c.label}</button>
        {msg && <span role={msg.ok ? "status" : "alert"} className={msg.ok ? "small" : "small alert-error"}>{msg.text}</span>}
      </div>
    </form>
  );
}

function fmtResult(out: unknown): string {
  if (out && typeof out === "object") {
    const o = out as Record<string, unknown>;
    const text = o.answer ?? o.text ?? o.status;
    if (text) return fmt(text);
  }
  return "";
}

/** The value that fills `{id}` in a section's item actions. */
export function itemId(section: Pick<Section, "itemKey">, item: Item): string {
  const v = item[section.itemKey ?? "id"];
  return v === undefined || v === null ? "" : String(v);
}

/** The list a section shows, from the list response (`itemsKey`: one key of an object response). */
export function sectionItems(section: Pick<Section, "itemsKey">, data: unknown): Item[] {
  if (!section.itemsKey) return toItems(data);
  const v = data && typeof data === "object" ? (data as Record<string, unknown>)[section.itemsKey] : undefined;
  return Array.isArray(v) ? (v as Item[]) : v && typeof v === "object" ? [v as Item] : [];
}

export function actionVisible(a: ItemAction, item: Item): boolean {
  return !a.showIf || a.showIf.values.includes((item[a.showIf.key] ?? null) as string | boolean | null);
}

/** An item action. Prompts and "are you sure" run inline (no browser pop-ups, which block the page and look foreign). */
function ActionButton({ a, id, item, vars, onDone }: { a: ItemAction; id: string; item: Item; vars: Record<string, string | undefined>; onDone: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  if (!actionVisible(a, item)) return null;
  async function run() {
    const v = { ...vars, id };
    let body = a.body ? (fillBody(a.body, v) as Record<string, unknown>) : undefined;
    if (a.prompt) body = { ...body, [a.prompt.key]: answer };
    setBusy(true);
    try {
      const out = await tools.send(a.method ?? "POST", fillPath(a.path, v), body);
      setErr(null);
      setAsking(false);
      setAnswer("");
      if (a.openUrl) {
        const url = (out as Record<string, unknown> | undefined)?.[a.openUrl];
        if (typeof url === "string" && /^https:\/\//.test(url)) window.open(url, "_blank", "noopener,noreferrer");
        else throw new Error("No live session link yet");
      }
      onDone();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Failed");
    } finally {
      setBusy(false);
    }
  }
  if (asking) {
    return (
      <form className="inline-ask" onSubmit={(e) => { e.preventDefault(); void run(); }} aria-label={a.label}>
        {a.prompt ? (
          <input aria-label={a.prompt.label} placeholder={a.prompt.label} value={answer} onChange={(e) => setAnswer(e.target.value)} autoFocus />
        ) : <span className="small">{a.label}?</span>}
        <button type="submit" className={`btn btn-sm${a.danger ? " btn-danger" : " btn-primary"}`} disabled={busy}>{busy ? "Working…" : a.danger ? `Yes, ${a.label.toLowerCase()}` : a.label}</button>
        <button type="button" className="btn btn-sm btn-ghost" onClick={() => { setAsking(false); setErr(null); }}>Cancel</button>
        {err && <span role="alert" className="small alert-error">{err}</span>}
      </form>
    );
  }
  return (
    <>
      <button type="button" className={`btn btn-sm${a.danger ? " btn-danger" : ""}`} disabled={busy}
        onClick={() => (a.prompt || a.danger ? setAsking(true) : void run())}>{a.label}</button>
      {err && <span role="alert" className="small alert-error">{err}</span>}
    </>
  );
}

export function SectionView({ section, vars }: { section: Section; vars: Record<string, string | undefined> }) {
  if (section.component === "anomaly-matches") {
    return <section className="card" aria-label={section.title}><h2>{section.title}</h2><AnomalyMatches /></section>;
  }
  return <ListSection section={section} vars={vars} />;
}

function ListSection({ section, vars }: { section: Section; vars: Record<string, string | undefined> }) {
  let path: string | null = null;
  try {
    path = section.list ? fillPath(section.list, vars) : null;
  } catch {
    path = null;
  }
  // A single record that does not exist yet (404, e.g. "no profile") is shown as empty, not as an error.
  const state = useApi(() => (path ? (section.single ? tools.get(path).catch((e) => {
    if (e instanceof ApiError && e.status === 404 && e.message !== "feature not enabled") return {};
    throw e;
  }) : section.itemsKey ? tools.get(path).then((d) => sectionItems(section, d)) : tools.list(path)) : Promise.resolve(null)), [path]);
  const [open, setOpen] = useState(false);
  const notReady = section.list && !path;
  return (
    <section className="card" aria-label={section.title}>
      <div className="spread">
        <h2>{section.title}</h2>
        {section.create && section.list && (
          <button type="button" className="btn btn-sm" aria-expanded={open} onClick={() => setOpen((o) => !o)}>{open ? "Cancel" : section.create.label}</button>
        )}
      </div>
      {section.create && (open || !section.list) && !notReady && (
        <div style={{ margin: "12px 0" }}><CreateForm section={section} vars={vars} onDone={() => { setOpen(false); state.reload(); }} /></div>
      )}
      {notReady ? <p className="muted">Choose a group first.</p>
        : !section.list ? null
        : state.error ? <p role="alert" className="alert alert-error">{state.error}</p>
                // null: the placeholder from before a group was picked, while the real list loads (useApi keeps old data).
        : state.loading || state.data == null ? <p className="muted" aria-live="polite">Loading…</p>
        : section.single ? <Record data={state.data} />
        : (state.data as Item[]).length === 0 ? <EmptyState />
        : (
          <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {(state.data as Item[]).map((item, i) => (
              <li key={itemId(section, item) || i} className="spread" style={{ borderTop: i ? "1px solid var(--border)" : undefined, paddingTop: i ? 12 : 0 }}>
                <div>
                  <strong>{pick(item, section.titleKeys)}</strong>
                  <div className="row small muted">
                    {(section.metaKeys ?? []).map((k) => fmt(item[k]) && (k === "status" || k === "state"
                      ? <StatusTag key={k} status={fmt(item[k])} label={`${k}: ${fmt(item[k])}`} />
                      : <span key={k} className="tag">{k.replace(/_/g, " ")}: {fmt(item[k])}</span>))}
                    {(item.label === "AI" || item.is_ai === true) && <span className="tag tag-ai">AI</span>}
                  </div>
                </div>
                {section.actions && <div className="row">{section.actions.map((a) => <ActionButton key={a.label} a={a} id={itemId(section, item)} item={item} vars={vars} onDone={state.reload} />)}</div>}
              </li>
            ))}
          </ul>
        )}
    </section>
  );
}

function Record({ data }: { data: unknown }) {
  if (!data || typeof data !== "object" || Object.keys(data).length === 0) return <EmptyState />;
  return (
    <dl className="kv">
      {Object.entries(data as Record<string, unknown>).map(([k, v]) => (
        <div key={k} className="row"><dt className="muted small" style={{ minWidth: 140 }}>{k.replace(/_/g, " ")}</dt><dd style={{ margin: 0 }}>{fmt(v)}</dd></div>
      ))}
    </dl>
  );
}

export function FeatureScreen({ feature }: { feature: Feature }) {
  const [groupId, setGroupId] = useState("");
  const flagProbe = useApi(
    () => {
      const probe = feature.flagged ? probePath(feature) : undefined;
      return probe ? tools.get(probe).then(() => true, (e) => !isFeatureDisabled(e)) : Promise.resolve(true);
    },
    [feature.slug],
  );
  const vars = { group_id: groupId || undefined };
  return (
    <>
      <PageHeader title={feature.label} subtitle={feature.description} actions={<div className="row"><PreviewTag />{feature.secondOpinion && <SecondOpinionButton contextKind={feature.secondOpinion} groupId={groupId || undefined} />}</div>} />
      <Notices items={feature.notices} />
      {flagProbe.data === false ? (
        <div className="card"><p className="muted">This feature is not enabled on this server yet.</p></div>
      ) : (
        <>
          {feature.needsGroup && <GroupPicker value={groupId} onChange={setGroupId} />}
          {feature.sections.map((s) => <SectionView key={s.title} section={s} vars={vars} />)}
        </>
      )}
    </>
  );
}
