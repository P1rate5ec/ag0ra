"use client";
import Link from "next/link";
import { useId, useMemo, useState } from "react";
import { searchArticles } from "@/content/help";
import { releasedArticles, useModuleOn } from "./Released";

/** Search box over the help articles (all client-side; nothing is sent anywhere). */
export function HelpSearch() {
  const [q, setQ] = useState("");
  const id = useId();
  const isOn = useModuleOn();
  const articles = useMemo(() => releasedArticles(isOn), [isOn]);
  const results = useMemo(() => searchArticles(q, articles), [q, articles]);
  return (
    <section className="stack" aria-label="Help articles">
      <div className="field">
        <label htmlFor={id}>Search help</label>
        <input id={id} type="search" value={q} placeholder="For example: passkey, delete account, block"
          onChange={(e) => setQ(e.target.value)} autoComplete="off" />
      </div>
      <p className="small muted" role="status" aria-live="polite">
        {q.trim() ? `${results.length} ${results.length === 1 ? "article" : "articles"} found` : `${articles.length} articles`}
      </p>
      {results.length === 0 ? (
        <p>No articles match. Try other words, or <Link href="/contact">contact us</Link>.</p>
      ) : (
        <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {results.map((a) => (
            <li key={a.slug} className="card">
              <h2 style={{ margin: 0, fontSize: 17 }}><Link href={`/help/${a.slug}`}>{a.title}</Link></h2>
              <p className="small muted" style={{ margin: "var(--space-2) 0 0" }}>{a.summary}</p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
