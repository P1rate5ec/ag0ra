"use client";
import Link from "next/link";
import { useState } from "react";
import { Async } from "@/components/ui";
import { business, CATEGORY_LABEL, type Category, type MyBusiness } from "@/lib/api/business";
import { useApi } from "@/lib/useApi";
import s from "./business.module.css";

/** The member's consent controls and incoming intro requests. Off by default: no row means no contact. */
export function ContactSettings({ me, onChange }: { me: MyBusiness; onChange: () => void }) {
  const [cats, setCats] = useState<Category[]>(me.optin.categories);
  const [saved, setSaved] = useState<string | null>(null);
  const toggle = (c: Category) => setCats((x) => (x.includes(c) ? x.filter((y) => y !== c) : [...x, c]));
  const save = async () => { await business.setOptIn({ categories: cats, paused: false }); setSaved("Saved."); onChange(); };
  const stop = async () => { await business.stopAll(); setCats([]); setSaved("All business intros stopped."); onChange(); };
  return (
    <div className="stack">
      <fieldset>
        <legend>Organisations may send me intro requests about</legend>
        <div className={s.chips}>
          {(Object.keys(CATEGORY_LABEL) as Category[]).map((c) => (
            <label key={c} className={s.chip}><input type="checkbox" checked={cats.includes(c)} onChange={() => toggle(c)} />{CATEGORY_LABEL[c]}</label>
          ))}
        </div>
        <p className="hint small muted" style={{ marginTop: "var(--space-2)" }}>
          Off unless you tick something. Organisations can never search for you or see these settings; a request you did not opt in to is simply refused.
        </p>
      </fieldset>
      <div className="row">
        <button className="btn btn-primary btn-sm" onClick={save}>Save</button>
        <button className="btn btn-danger btn-sm" onClick={stop}>Stop all business intros</button>
        {saved && <span className="small" role="status">{saved}</span>}
      </div>
    </div>
  );
}

export function Intros({ me, onChange }: { me: MyBusiness; onChange: () => void }) {
  if (me.intros.length === 0) return <p className="muted small">No intro requests.</p>;
  return (
    <div className="stack">
      {me.intros.map((i) => (
        <article key={i.id} className={s.brief} aria-label={`Intro from ${i.org}`}>
          <div className={s.meta}>{i.org} · {CATEGORY_LABEL[i.category]} · {i.status}</div>
          <p className="small" style={{ margin: "var(--space-1) 0" }}>{i.message}</p>
          {i.status === "pending" && (
            <div className="row">
              <button className="btn btn-primary btn-sm" onClick={async () => { await business.answerIntro(i.id, true); onChange(); }}>Accept and open a chat</button>
              <button className="btn btn-sm" onClick={async () => { await business.answerIntro(i.id, false); onChange(); }}>Decline</button>
            </div>
          )}
        </article>
      ))}
    </div>
  );
}

export function MemberSide() {
  const st = useApi(() => business.me());
  return (
    <Async state={st}>
      {(me) => (
        <div className="stack">
          <h3 className="small muted" style={{ margin: 0 }}>Intro requests</h3>
          <Intros me={me} onChange={st.reload} />
          <h3 className="small muted" style={{ margin: "var(--space-4) 0 0" }}>Your contact settings</h3>
          <ContactSettings me={me} onChange={st.reload} />
        </div>
      )}
    </Async>
  );
}

export function MyOrgs({ me }: { me: MyBusiness }) {
  if (me.orgs.length === 0) return null;
  return (
    <ul className="stack" style={{ listStyle: "none", padding: 0 }} aria-label="Your organisations">
      {me.orgs.map((o) => (
        <li key={o.seat_id} className="spread">
          <Link href={`/business/${o.slug}`}>{o.name}</Link>
          <span className={s.meta}>{o.role}{o.accepted ? "" : " (invite pending)"} · {o.plan.replace("_", " ")}</span>
          {!o.accepted && <button className="btn btn-sm" onClick={() => business.answerSeat(o.seat_id, true)}>Accept seat</button>}
        </li>
      ))}
    </ul>
  );
}
