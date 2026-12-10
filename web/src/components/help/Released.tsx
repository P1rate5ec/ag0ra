"use client";
/** Help content that describes a switched-off feature is not shown (third-pass N3: a feature that is off is hidden,
 * not explained). GET /v1/features decides; while it loads, nothing module-specific is shown (fail closed). */
import Link from "next/link";
import { useCallback } from "react";
import { useFeatures } from "@/lib/useFeatures";
import { isEnabled } from "@/lib/release";
import { HELP_ARTICLES, findArticle, type HelpArticle } from "@/content/help";
import { releasedBlocks } from "@/content/help/types";
import { itemText, WHATS_NEW } from "@/content/help/whatsNew";
import { Blocks } from "./RichText";

/** `(module) => whether it is on` for the current reader (signed in or not). */
export function useModuleOn(): (module: string | undefined) => boolean {
  const f = useFeatures();
  return useCallback((module: string | undefined) => isEnabled(f.data, module), [f.data]);
}

export function releasedArticles(isOn: (m: string | undefined) => boolean): HelpArticle[] {
  return HELP_ARTICLES.filter((a) => isOn(a.module));
}

/** One help article, its body without the parts about switched-off features, and a link to the next one shown. */
export function HelpArticleView({ slug }: { slug: string }) {
  const isOn = useModuleOn();
  const a = findArticle(slug);
  if (!a) return null;
  if (!isOn(a.module)) {
    return (
      <article className="stack" aria-labelledby="article-title">
        <h1 id="article-title">Not available yet</h1>
        <p className="lead">This part of Agora is not open yet. <Link href="/help">See all help articles</Link>.</p>
      </article>
    );
  }
  const shown = releasedArticles(isOn);
  const next = shown[shown.indexOf(a) + 1];
  return (
    <>
      <nav aria-label="Breadcrumb" className="small"><Link href="/help">Help</Link> / {a.title}</nav>
      <article className="stack" aria-labelledby="article-title">
        <h1 id="article-title">{a.title}</h1>
        <p className="lead">{a.summary}</p>
        <Blocks blocks={releasedBlocks(a.body, (m) => isOn(m))} />
      </article>
      <div className="spread small">
        <Link href="/help">All help articles</Link>
        {next && <Link href={`/help/${next.slug}`}>Next: {next.title} →</Link>}
      </div>
    </>
  );
}

/** The changelog without entries about switched-off features. */
export function WhatsNewList() {
  const isOn = useModuleOn();
  const entries = WHATS_NEW.map((e) => ({ ...e, items: e.items.filter((i) => typeof i === "string" || isOn(i.module)) }))
    .filter((e) => e.items.length > 0);
  return (
    <>
      {entries.map((e) => (
        <section key={e.date} className="card stack" aria-labelledby={`wn-${e.date}`}>
          <p className="small muted" style={{ margin: 0 }}><time dateTime={e.date}>{e.date}</time></p>
          <h2 id={`wn-${e.date}`} style={{ margin: 0 }}>{e.title}</h2>
          <ul style={{ margin: 0 }}>{e.items.map((it) => <li key={itemText(it)}>{itemText(it)}</li>)}</ul>
        </section>
      ))}
    </>
  );
}
