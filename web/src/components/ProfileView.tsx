"use client";
import type { Profile } from "@/lib/api/profile";
import type { Work } from "@/lib/api/integrations";
import type { FeedStatus } from "@/lib/api/feed";
import { isMessageKey, useT } from "@/lib/i18n";
import { Avatar, Tags } from "./ui";

export function ProfileView({ p, works, posts, actions }: {
  p: Profile; works?: Work[]; posts?: FeedStatus[]; actions?: React.ReactNode;
}) {
  const t = useT();
  const career = p.career_stage ? (isMessageKey(`ob.career.${p.career_stage}`) ? t(`ob.career.${p.career_stage}` as never) : p.career_stage) : "";
  return (
    <div className="stack">
      <section className="card stack" aria-labelledby="pv-name">
        <div className="spread">
          <div className="row">
            <Avatar name={p.display_name} large />
            <div>
              <h1 id="pv-name" style={{ margin: 0 }}>{p.display_name}</h1>
              <span className="muted">{[career, p.fields.join(", ")].filter(Boolean).join(" · ")}</span>
              {p.mastodon_acct && <div className="small muted">@{p.mastodon_acct}</div>}
            </div>
          </div>
          {actions}
        </div>
        {p.bio && <p>{p.bio}</p>}
        <dl className="stack" style={{ margin: 0 }}>
          {p.methods.length > 0 && <div><dt className="small muted">Methods</dt><dd style={{ margin: 0 }}><Tags items={p.methods} label="Methods" /></dd></div>}
          {p.topics.length > 0 && <div><dt className="small muted">Topics</dt><dd style={{ margin: 0 }}><Tags items={p.topics} label="Topics" /></dd></div>}
          {p.goals.length > 0 && <div><dt className="small muted">Looking for</dt><dd style={{ margin: 0 }}><Tags items={p.goals} label="Goals" /></dd></div>}
          {p.open_questions.length > 0 && (
            <div><dt className="small muted">Open questions</dt>
              <dd style={{ margin: 0 }}><ul>{p.open_questions.map((q) => <li key={q}>{q}</li>)}</ul></dd></div>
          )}
          {p.availability && <div><dt className="small muted">Availability</dt><dd style={{ margin: 0 }}>{p.availability}</dd></div>}
          {Object.keys(p.links).length > 0 && (
            <div><dt className="small muted">Links</dt>
              <dd style={{ margin: 0 }} className="row">{Object.entries(p.links).map(([k, url]) => <a key={k} href={url} target="_blank" rel="noreferrer nofollow">{k}</a>)}</dd></div>
          )}
        </dl>
      </section>
      <section className="card" aria-labelledby="pv-papers">
        <h2 id="pv-papers">Papers</h2>
        {works && works.length > 0 ? (
          <ul className="stack" style={{ paddingLeft: 18, margin: 0 }}>
            {works.map((w) => (
              <li key={w.doi ?? w.title}>
                {w.doi ? <a href={`https://doi.org/${w.doi}`} target="_blank" rel="noreferrer">{w.title}</a> : w.title}
                {w.year && <span className="muted"> ({w.year})</span>}
                {w.unverified ? <span className="tag" style={{ marginLeft: 8 }}>{t("oi.unverified")}</span>
                  : w.verified ? <span className="tag tag-accent" style={{ marginLeft: 8 }}>{t("oi.verifiedTag")}</span> : null}
              </li>
            ))}
          </ul>
        ) : <p className="muted">No papers imported.</p>}
      </section>
      <section className="card" aria-labelledby="pv-posts">
        <h2 id="pv-posts">Posts</h2>
        {posts && posts.length > 0 ? posts.map((s) => <p key={s.id} style={{ whiteSpace: "pre-wrap" }}>{s.text}</p>)
          : <p className="muted">No public posts.</p>}
      </section>
    </div>
  );
}
