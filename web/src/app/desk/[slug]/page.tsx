import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { envConfig } from "@/lib/config";
import { deskOwner, MOCK_DESK, publicDeskPath, type PublicDesk } from "@/lib/api/frontdesk";
import { AskDesk } from "./AskDesk";

/** PUBLIC Front Desk page: server-rendered and indexable, no sign-in needed. */
export const revalidate = 300;

async function load(slug: string): Promise<PublicDesk | null> {
  const cfg = envConfig({
    NEXT_PUBLIC_API_URL: process.env.NEXT_PUBLIC_API_URL,
    NEXT_PUBLIC_API_MOCK: process.env.NEXT_PUBLIC_API_MOCK,
  });
  if (cfg.mock) return slug === MOCK_DESK.slug ? MOCK_DESK : null;
  try {
    const res = await fetch(`${cfg.apiUrl}/v1${publicDeskPath(slug)}`, { next: { revalidate: 300 } });
    if (!res.ok) return null;
    return (await res.json()) as PublicDesk;
  } catch {
    return null;
  }
}

export async function generateMetadata({ params }: { params: Promise<{ slug: string }> }): Promise<Metadata> {
  const d = await load((await params).slug);
  if (!d) return { title: "Desk not found · Agora" };
  return { title: `${d.title} · Front Desk · Agora`, description: d.abstract?.slice(0, 200) ?? undefined, robots: { index: true, follow: true } };
}

export default async function PublicDeskPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const d = await load(slug);
  if (!d) notFound();
  const owner = deskOwner(d);
  const authors = Array.isArray(d.authors) ? d.authors.join(", ") : d.authors;
  const jsonLd = { "@context": "https://schema.org", "@type": "ScholarlyArticle", headline: d.title, author: authors, datePublished: d.year ? String(d.year) : undefined, identifier: d.doi ?? undefined };
  return (
    <main className="main" style={{ margin: "0 auto" }}>
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd).replace(/</g, "\\u003c") }} />
      <p className="small muted"><Link href="/">Agora</Link> · Front Desk</p>
      <h1>{d.title}</h1>
      <p className="muted">{authors}{d.year ? ` · ${d.year}` : ""}{d.doi ? <> · <a href={`https://doi.org/${d.doi}`}>doi:{d.doi}</a></> : null}</p>
      {owner.name && <p className="small">Desk run by {owner.name}{owner.verified ? " (verified author)" : ""}</p>}
      {d.away && <p className="notice">{d.away_message || "The author is away; the desk is answering from the paper."}</p>}
      {d.abstract && <section className="card"><h2>Abstract</h2><p>{d.abstract}</p></section>}
      <section className="card" aria-label="Questions">
        <h2>Questions readers asked</h2>
        {!d.top_questions?.length ? <p className="muted">No questions yet.</p> : d.top_questions.map((q) => (
          <div key={q.id} style={{ marginBottom: 12 }}>
            <strong>{q.question}</strong>
            {q.answer && <p style={{ margin: "4px 0" }}>{q.answer}</p>}
            <span className={`tag${q.answered_by === "desk" ? " tag-ai" : ""}`}>{q.label}</span>
          </div>
        ))}
      </section>
      {d.accepting_questions !== false && <AskDesk slug={d.slug} aiLabel={d.ai_label} />}
      {d.join && <p className="small muted" style={{ marginTop: 16 }}>{d.join.message} <Link href="/signin">Join Agora</Link></p>}
    </main>
  );
}
