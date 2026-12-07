import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { findArticle, HELP_ARTICLES } from "@/content/help";
import { PublicPage } from "@/components/help/PublicPage";
import { Blocks } from "@/components/help/RichText";

export function generateStaticParams() {
  return HELP_ARTICLES.map((a) => ({ slug: a.slug }));
}

export async function generateMetadata({ params }: { params: Promise<{ slug: string }> }): Promise<Metadata> {
  const a = findArticle((await params).slug);
  return a ? { title: `${a.title} · Help`, description: a.summary } : { title: "Help" };
}

export default async function HelpArticlePage({ params }: { params: Promise<{ slug: string }> }) {
  const a = findArticle((await params).slug);
  if (!a) notFound();
  const i = HELP_ARTICLES.indexOf(a);
  const next = HELP_ARTICLES[i + 1];
  return (
    <PublicPage label="Help centre">
      <nav aria-label="Breadcrumb" className="small"><Link href="/help">Help</Link> / {a.title}</nav>
      <article className="stack" aria-labelledby="article-title">
        <h1 id="article-title">{a.title}</h1>
        <p className="lead">{a.summary}</p>
        <Blocks blocks={a.body} />
      </article>
      <div className="spread small">
        <Link href="/help">All help articles</Link>
        {next && <Link href={`/help/${next.slug}`}>Next: {next.title} →</Link>}
      </div>
      <p className="small muted">Still stuck? <Link href="/contact">Contact us</Link>.</p>
    </PublicPage>
  );
}
