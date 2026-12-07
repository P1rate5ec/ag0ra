import type { LegalDoc } from "@/content/legal/types";
import { DRAFT_NOTICE } from "@/content/legal/types";
import { Blocks } from "./RichText";

/** A legal draft: visible draft notice first, then a table of contents and the sections. */
export function LegalDocument({ doc }: { doc: LegalDoc }) {
  return (
    <article className="stack legal-doc" aria-labelledby="legal-title">
      <p role="note" className="alert alert-warning"><strong>{DRAFT_NOTICE}</strong></p>
      <h1 id="legal-title">{doc.title}</h1>
      <p className="small muted">Last updated <time dateTime={doc.updated}>{doc.updated}</time></p>
      <Blocks blocks={doc.intro} />
      <nav aria-label="Contents" className="card">
        <ol className="small" style={{ margin: 0 }}>
          {doc.sections.map((s) => <li key={s.id}><a href={`#${s.id}`}>{s.heading.replace(/^\d+\.\s*/, "")}</a></li>)}
        </ol>
      </nav>
      {doc.sections.map((s) => (
        <section key={s.id} id={s.id} aria-labelledby={`${s.id}-h`} className="stack">
          <h2 id={`${s.id}-h`}>{s.heading}</h2>
          <Blocks blocks={s.body} level={3} />
        </section>
      ))}
    </article>
  );
}
