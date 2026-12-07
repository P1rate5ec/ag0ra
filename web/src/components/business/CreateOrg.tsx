"use client";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { business, CATEGORY_LABEL, STAGE_LABEL, type Category, type OrgKind } from "@/lib/api/business";
import s from "./business.module.css";

export function CreateOrg() {
  const router = useRouter();
  const [name, setName] = useState("");
  const [kind, setKind] = useState<OrgKind>("startup");
  const [tagline, setTagline] = useState("");
  const [fields, setFields] = useState("");
  const [stage, setStage] = useState("idea");
  const [looking, setLooking] = useState<Category[]>([]);
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const org = await business.createOrg({ name, kind, tagline, stage, looking_for: looking,
        fields: fields.split(",").map((f) => f.trim()).filter(Boolean) });
      router.push(`/business/${org.slug}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the page");
    }
  };
  return (
    <form className="stack" onSubmit={submit} aria-label="Create an organisation page">
      <div className={s.filters}>
        <div className="field"><label htmlFor="org-name">Name</label>
          <input id="org-name" type="text" required minLength={2} maxLength={120} value={name} onChange={(e) => setName(e.target.value)} /></div>
        <div className="field"><label htmlFor="org-kind">Type</label>
          <select id="org-kind" value={kind} onChange={(e) => setKind(e.target.value as OrgKind)}>
            <option value="startup">Startup (free listing)</option><option value="business">Business (paid)</option>
          </select></div>
        <div className="field"><label htmlFor="org-stage">Stage</label>
          <select id="org-stage" value={stage} onChange={(e) => setStage(e.target.value)}>
            {Object.entries(STAGE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select></div>
      </div>
      <div className="field"><label htmlFor="org-tagline">One line about you</label>
        <input id="org-tagline" type="text" maxLength={200} value={tagline} onChange={(e) => setTagline(e.target.value)} /></div>
      <div className="field"><label htmlFor="org-fields">Fields (comma separated)</label>
        <input id="org-fields" type="text" value={fields} onChange={(e) => setFields(e.target.value)} placeholder="Ecology, Machine learning" /></div>
      <fieldset><legend>Looking for</legend>
        <div className={s.chips}>
          {(Object.keys(CATEGORY_LABEL) as Category[]).map((c) => (
            <label key={c} className={s.chip}><input type="checkbox" checked={looking.includes(c)}
              onChange={() => setLooking((x) => (x.includes(c) ? x.filter((y) => y !== c) : [...x, c]))} />{CATEGORY_LABEL[c]}</label>
          ))}
        </div></fieldset>
      {error && <p role="alert" className="alert alert-error">{error}</p>}
      <p className="small muted">You stay the owner and can invite teammates. Your organisation will never see a list of members.</p>
      <div><button className="btn btn-primary" type="submit">Create page</button></div>
    </form>
  );
}
