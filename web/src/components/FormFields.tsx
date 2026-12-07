"use client";
// Inputs for registry create forms (src/lib/features.ts Field types) and the async step that turns a submitted form
// into input values: file hashes and encryption run in the browser (src/lib/browserCrypto.ts).
import { useState } from "react";
import type { Field } from "@/lib/features";
import { account, groups, requests } from "@/lib/api";
import { tools } from "@/lib/api/tools";
import { useApi } from "@/lib/useApi";
import { download, encryptFile, sha256Hex, x25519KeyPair } from "@/lib/browserCrypto";
import { InstallsPicker } from "./WorkspaceInstalls";

type Opt = { value: string; label: string };

function optionsFromResponse(data: unknown, f: Field): Opt[] {
  const src = f.optionsFrom!;
  const raw = data && typeof data === "object" ? (data as Record<string, unknown>)[src.key] : undefined;
  if (typeof raw === "string") return [{ value: raw, label: raw }];
  if (!Array.isArray(raw)) return [];
  return raw.map((x) => {
    if (typeof x === "string") return { value: x, label: x };
    const o = x as Record<string, unknown>;
    const value = String(o[src.value ?? "id"] ?? "");
    return { value, label: String(o[src.label ?? "label"] ?? value) };
  });
}

function SelectInput({ f, id }: { f: Field; id: string }) {
  const remote = useApi(() => (f.optionsFrom ? tools.get(f.optionsFrom.path) : Promise.resolve(null)), [f.optionsFrom?.path]);
  let opts: Opt[] = (f.options ?? []).map((o) => ({ value: o, label: o.replace(/_/g, " ") }));
  if (f.optionsFrom && remote.data) {
    const got = optionsFromResponse(remote.data, f);
    if (got.length) opts = got;
  }
  return (
    <select id={id} name={f.name} required={f.required} defaultValue={opts[0]?.value} key={opts.map((o) => o.value).join("|")}>
      {opts.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>
  );
}

function GroupInput({ f, id }: { f: Field; id: string }) {
  const state = useApi(() => groups.mine(), []);
  return (
    <select id={id} name={f.name} required={f.required} defaultValue="">
      <option value="" disabled>{state.loading ? "Loading…" : state.data?.length ? "Choose a group" : "You are not in a group yet"}</option>
      {(state.data ?? []).map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
    </select>
  );
}

/** One of the member's connections by name, "Me" where it makes sense, or a pasted member id. Sends the user id. */
function PersonInput({ f, id }: { f: Field; id: string }) {
  const state = useApi(async () => {
    const [list, me] = await Promise.all([requests.connections().catch(() => []), f.includeMe ? account.me().catch(() => null) : null]);
    return { list, me };
  }, [f.includeMe]);
  const [other, setOther] = useState(false);
  const people = state.data?.list ?? [];
  if (other) {
    return (
      <div className="row">
        <input id={id} name={f.name} required={f.required} placeholder="Their member id (on their profile page)" style={{ flex: 1 }} autoComplete="off" />
        <button type="button" className="btn btn-sm btn-ghost" onClick={() => setOther(false)}>Pick from my connections</button>
      </div>
    );
  }
  return (
    <select id={id} name={f.name} required={f.required} defaultValue=""
      onChange={(e) => { if (e.target.value === "__other") { e.target.value = ""; setOther(true); } }}>
      <option value="" disabled>{state.loading ? "Loading…" : people.length || state.data?.me ? "Choose a person" : "No connections yet"}</option>
      {state.data?.me && <option value={state.data.me.user_id}>Me ({state.data.me.display_name || "you"})</option>}
      {people.map((c) => <option key={c.user_id} value={c.user_id}>{c.display_name}</option>)}
      <option value="__other">Someone else (paste their member id)…</option>
    </select>
  );
}

/** Tick any of the options; sent as a list. */
function MultiInput({ f, id }: { f: Field; id: string }) {
  return (
    <div id={id} role="group" aria-label={f.label} className="choice-grid">
      {(f.options ?? []).map((o) => (
        <label key={o} className="check"><input type="checkbox" name={f.name} value={o} /> {o.replace(/_/g, " ")}</label>
      ))}
    </div>
  );
}

function AdminKeyInput({ f, id }: { f: Field; id: string }) {
  const [pub, setPub] = useState("");
  const [priv, setPriv] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function generate() {
    try {
      const k = await x25519KeyPair();
      setPub(k.publicB64);
      setPriv(k.privatePkcs8B64);
      setErr(null);
    } catch {
      setErr("This browser cannot make X25519 keys; paste a public key made with age-keygen instead.");
    }
  }
  return (
    <div className="stack">
      <div className="row">
        <input id={id} name={f.name} value={pub} onChange={(e) => setPub(e.target.value)} required={f.required}
          placeholder="base64 public key or age1…" style={{ flex: 1 }} />
        <button type="button" className="btn btn-sm" onClick={generate}>Generate in this browser</button>
      </div>
      {priv && (
        <p className="notice" role="note">
          Save your private key now (PKCS#8, base64). Agora never sees it and cannot recover it:{" "}
          <code style={{ wordBreak: "break-all" }}>{priv}</code>
        </p>
      )}
      {err && <span role="alert" className="small alert-error">{err}</span>}
    </div>
  );
}

export function FieldInput({ f, id }: { f: Field; id: string }) {
  switch (f.type) {
    case "textarea":
    case "json":
      return <textarea id={id} name={f.name} required={f.required} defaultValue={f.initial} rows={f.type === "json" ? 6 : undefined}
        spellCheck={f.type === "json" ? false : undefined} style={f.type === "json" ? { fontFamily: "var(--font-mono, monospace)" } : undefined} />;
    case "select":
      return <SelectInput f={f} id={id} />;
    case "group":
      return <GroupInput f={f} id={id} />;
    case "admin-key":
      return <AdminKeyInput f={f} id={id} />;
    case "installs":
      return <InstallsPicker name={f.name} id={id} />;
    case "person":
      return <PersonInput f={f} id={id} />;
    case "multi":
      return <MultiInput f={f} id={id} />;
    case "file-sha256":
      return <input id={id} name={f.name} type="file" required={f.required} />;
    default:
      return <input id={id} name={f.name} defaultValue={f.initial}
        type={f.type === "number" ? "number" : f.type === "date" ? "date" : "text"} required={f.required} />;
  }
}

/** Whether a field gets an input on screen. */
export function isRendered(f: Field): boolean {
  return f.fixed === undefined && f.type !== "key-b64";
}

/**
 * Read the submitted form into input values (undefined = not sent). Hashes (and, with encryptKeyField, encrypts) chosen
 * files in the browser. Throws an Error with a message for the user on bad input.
 */
export async function collectValues(fields: Field[], form: HTMLFormElement): Promise<{ values: Record<string, unknown>; note: string }> {
  const fd = new FormData(form);
  const values: Record<string, unknown> = {};
  const notes: string[] = [];
  for (const f of fields) {
    if (!isRendered(f)) continue;
    const raw = fd.get(f.name);
    if (f.type === "checkbox") {
      values[f.name] = !!(form.elements.namedItem(f.name) as HTMLInputElement | null)?.checked;
      continue;
    }
    if (f.type === "multi") {
      const picked = fd.getAll(f.name).filter((v): v is string => typeof v === "string");
      if (picked.length) values[f.name] = picked;
      else if (f.required) throw new Error(`${f.label}: pick at least one`);
      continue;
    }
    if (f.type === "file-sha256") {
      if (!(raw instanceof Blob) || raw.size === 0) continue;
      if (f.encryptKeyField) {
        const enc = await encryptFile(raw);
        values[f.name] = enc.sha256;
        values[f.encryptKeyField] = enc.keyB64;
        download(enc.ciphertext, `${(raw as File).name || "artifact"}.enc`);
        notes.push("The encrypted copy was downloaded: store it at the location you gave. Agora keeps only its hash and the sealed key.");
      } else {
        values[f.name] = await sha256Hex(raw);
      }
      continue;
    }
    const s = typeof raw === "string" ? raw.trim() : "";
    if (s === "") continue;
    if (f.type === "number") values[f.name] = Number(s);
    else if (f.type === "list") values[f.name] = s.split(",").map((x) => x.trim()).filter(Boolean);
    else if (f.type === "installs") values[f.name] = JSON.parse(s) as unknown;
    else if (f.type === "json") {
      try {
        values[f.name] = JSON.parse(s);
      } catch {
        throw new Error(`${f.label}: not valid JSON`);
      }
    } else values[f.name] = s;
  }
  return { values, note: notes.join(" ") };
}
