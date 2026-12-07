"use client";
import { useState } from "react";
import { Async } from "@/components/ui";
import { business, CATEGORY_LABEL, STAGE_LABEL, type Category, type Org } from "@/lib/api/business";
import { useApi } from "@/lib/useApi";
import { BriefItem } from "./Briefs";
import { PlanCards } from "./Plans";
import { Section } from "./Section";
import s from "./business.module.css";

function NewBrief({ slug, onDone }: { slug: string; onDone: () => void }) {
  const [category, setCategory] = useState<Category>("beta_testing");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [compensation, setCompensation] = useState("");
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await business.createBrief(slug, { category, title, body, compensation });
      setTitle(""); setBody(""); setCompensation(""); setError(null);
      onDone();
    } catch (err) { setError(err instanceof Error ? err.message : "Could not post the brief"); }
  };
  return (
    <form className="stack" onSubmit={submit} aria-label="Post a brief">
      <div className="field"><label htmlFor="brief-cat">Kind</label>
        <select id="brief-cat" value={category} onChange={(e) => setCategory(e.target.value as Category)}>
          {(Object.keys(CATEGORY_LABEL) as Category[]).map((c) => <option key={c} value={c}>{CATEGORY_LABEL[c]}</option>)}
        </select></div>
      <div className="field"><label htmlFor="brief-title">Title</label>
        <input id="brief-title" type="text" required minLength={4} maxLength={160} value={title} onChange={(e) => setTitle(e.target.value)} /></div>
      <div className="field"><label htmlFor="brief-body">What you need</label>
        <textarea id="brief-body" required minLength={20} maxLength={6000} value={body} onChange={(e) => setBody(e.target.value)} /></div>
      <div className="field"><label htmlFor="brief-comp">Compensation (optional)</label>
        <input id="brief-comp" type="text" maxLength={200} value={compensation} onChange={(e) => setCompensation(e.target.value)} /></div>
      {error && <p role="alert" className="alert alert-error">{error}</p>}
      <div><button className="btn btn-primary btn-sm" type="submit">Post brief</button></div>
    </form>
  );
}

function OwnerTools({ org, reload }: { org: Org; reload: () => void }) {
  const hands = useApi(() => business.hands(org.slug), [org.slug]);
  const usage = useApi(() => business.usage(org.slug), [org.slug]);
  const plans = useApi(() => business.plans());
  const [planMsg, setPlanMsg] = useState<string | null>(null);
  return (
    <>
      <Section num="03" kanji="手" title="Raised hands" id="hands" lede="Members who said they are interested. You see their pen name, badges and note. Accepting opens a direct chat.">
        <Async state={hands} empty={(d) => d.length === 0}>
          {(items) => (
            <div className="stack">
              {items.map((h) => (
                <article key={h.id} className={s.brief} aria-label={`Raised hand from ${h.member.pen_name}`}>
                  <div className={s.meta}>{h.member.pen_name}{h.member.badges.length ? ` · ${h.member.badges.join(", ")}` : ""} · {h.status}</div>
                  {h.note && <p className="small" style={{ margin: "var(--space-1) 0" }}>{h.note}</p>}
                  {h.status === "pending" && (
                    <div className="row">
                      <button className="btn btn-primary btn-sm" onClick={async () => { await business.answerHand(h.id, true); hands.reload(); }}>Accept</button>
                      <button className="btn btn-sm" onClick={async () => { await business.answerHand(h.id, false); hands.reload(); }}>Decline</button>
                    </div>
                  )}
                </article>
              ))}
            </div>
          )}
        </Async>
      </Section>
      <Section num="04" kanji="書" title="Post a brief" id="new-brief">
        <NewBrief slug={org.slug} onDone={() => { reload(); usage.reload(); }} />
      </Section>
      <Section num="05" kanji="価" title="Plan and usage" id="usage">
        <Async state={usage}>
          {(u) => (
            <p className="small">
              {u.label}: {u.open_briefs}/{u.open_briefs_quota} open briefs · {u.intros_used}/{u.intros_quota} intro requests this month · {u.seats_quota} seats
            </p>
          )}
        </Async>
        <Async state={plans}>
          {(info) => (
            <div className="stack">
              <PlanCards info={{ ...info, plans: info.plans.filter((p) => p.kinds.includes(org.kind)) }} />
              <div className="row">
                {info.plans.filter((p) => p.kinds.includes(org.kind) && p.label !== org.plan_label).map((p) => (
                  <button key={p.id} className="btn btn-sm" onClick={async () => setPlanMsg((await business.requestPlan(org.slug, p.id, "monthly")).note)}>
                    Request {p.label}
                  </button>
                ))}
              </div>
              {planMsg && <p className="small" role="status">{planMsg}</p>}
            </div>
          )}
        </Async>
      </Section>
    </>
  );
}

export function OrgDetail({ slug }: { slug: string }) {
  const st = useApi(() => business.org(slug), [slug]);
  return (
    <Async state={st}>
      {(org) => (
        <>
          <header className={s.hero}>
            <div>
              <p className={s.eyebrow}>{org.kind === "startup" ? "Startup" : "Business"} · {STAGE_LABEL[org.stage] ?? org.stage}{org.location ? ` · ${org.location}` : ""}</p>
              <h1 className={s.title}>{org.name}{org.verified && <span className={s.verified} title="Verified by Agora staff"> ✓</span>}</h1>
              {org.tagline && <p className={s.lede}>{org.tagline}</p>}
            </div>
            <span className={s.mark} lang="ja" aria-hidden="true">{org.kind === "startup" ? "創" : "商"}</span>
          </header>
          <Section num="01" kanji="誌" title="About" id="about">
            {org.about && <p>{org.about}</p>}
            <p className={s.meta}>{org.fields.join(" · ")}{org.team_size ? ` · team of ${org.team_size}` : ""}{org.founded_year ? ` · since ${org.founded_year}` : ""}</p>
            {org.looking_for.length > 0 && <p className="small">Looking for: {org.looking_for.map((c) => CATEGORY_LABEL[c]).join(", ")}</p>}
            {org.website && <p className="small"><a href={org.website} rel="noopener noreferrer nofollow" target="_blank">{org.website}</a></p>}
          </Section>
          <Section num="02" kanji="募" title="Open briefs" id="org-briefs">
            {org.open_briefs.length === 0 ? <p className="muted small">No open briefs.</p> : org.open_briefs.map((b) => <BriefItem key={b.id} brief={b} showOrg={false} canRaise={!org.my_role} />)}
          </Section>
          {org.my_role && <OwnerTools org={org} reload={st.reload} />}
        </>
      )}
    </Async>
  );
}
