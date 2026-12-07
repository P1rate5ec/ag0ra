"use client";
import Link from "next/link";
import { useState } from "react";
import { Async } from "@/components/ui";
import { business, CATEGORY_LABEL, STAGE_LABEL, type Category } from "@/lib/api/business";
import { useApi } from "@/lib/useApi";
import s from "./business.module.css";

export function Directory() {
  const [kind, setKind] = useState("");
  const [field, setField] = useState("");
  const [lookingFor, setLookingFor] = useState("");
  const st = useApi(() => business.directory({ kind: kind || undefined, field: field || undefined, looking_for: lookingFor || undefined }), [kind, field, lookingFor]);
  return (
    <>
      <div className={s.filters}>
        <div className="field"><label htmlFor="biz-kind">Type</label>
          <select id="biz-kind" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">All</option><option value="startup">Startups</option><option value="business">Businesses</option>
          </select></div>
        <div className="field"><label htmlFor="biz-field">Field</label>
          <input id="biz-field" type="search" value={field} onChange={(e) => setField(e.target.value)} placeholder="e.g. Ecology" /></div>
        <div className="field"><label htmlFor="biz-looking">Looking for</label>
          <select id="biz-looking" value={lookingFor} onChange={(e) => setLookingFor(e.target.value)}>
            <option value="">Anything</option>
            {(Object.keys(CATEGORY_LABEL) as Category[]).map((c) => <option key={c} value={c}>{CATEGORY_LABEL[c]}</option>)}
          </select></div>
      </div>
      <Async state={st} empty={(d) => d.length === 0}>
        {(orgs) => (
          <div className={s.cards}>
            {orgs.map((o) => (
              <Link key={o.slug} href={`/business/${o.slug}`} className={s.card}>
                <div className={s.cardHead}>
                  <span className={s.cardName}>{o.name}</span>
                  {o.verified && <span className={s.verified}>✓ verified</span>}
                </div>
                <span className={s.meta}>{o.kind === "startup" ? "Startup" : "Business"} · {STAGE_LABEL[o.stage] ?? o.stage}{o.location ? ` · ${o.location}` : ""}</span>
                {o.tagline && <span className="small">{o.tagline}</span>}
                <span className={s.meta}>{o.fields.join(" · ")}</span>
                {o.looking_for.length > 0 && <span className="small">Looking for: {o.looking_for.map((c) => CATEGORY_LABEL[c]).join(", ")}</span>}
                <span className={s.meta}>{o.open_briefs} open brief{o.open_briefs === 1 ? "" : "s"}</span>
              </Link>
            ))}
          </div>
        )}
      </Async>
    </>
  );
}
