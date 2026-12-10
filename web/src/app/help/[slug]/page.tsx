import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { findArticle, HELP_ARTICLES } from "@/content/help";
import { PublicPage } from "@/components/help/PublicPage";
import { HelpArticleView } from "@/components/help/Released";

export function generateStaticParams() {
  return HELP_ARTICLES.map((a) => ({ slug: a.slug }));
}

export async function generateMetadata({ params }: { params: Promise<{ slug: string }> }): Promise<Metadata> {
  const a = findArticle((await params).slug);
  // An article about a feature that may be switched off is not named in the page title (the page decides).
  return a && !a.module ? { title: `${a.title} · Help`, description: a.summary } : { title: "Help" };
}

export default async function HelpArticlePage({ params }: { params: Promise<{ slug: string }> }) {
  const a = findArticle((await params).slug);
  if (!a) notFound();
  return (
    <PublicPage label="Help centre">
      <HelpArticleView slug={a.slug} />
      <p className="small muted">Still stuck? <Link href="/contact">Contact us</Link>.</p>
    </PublicPage>
  );
}
