import { ACCOUNT } from "./articles-account";
import { BASICS } from "./articles-basics";
import { blocksText, type HelpArticle } from "./types";

export type { HelpArticle } from "./types";

/** Help centre articles in reading order. The last basics article ("Contact us") is moved to the end. */
export const HELP_ARTICLES: HelpArticle[] = [
  ...BASICS.filter((a) => a.slug !== "contact-us"),
  ...ACCOUNT,
  ...BASICS.filter((a) => a.slug === "contact-us"),
];

export function findArticle(slug: string): HelpArticle | undefined {
  return HELP_ARTICLES.find((a) => a.slug === slug);
}

/** Simple ranked search: every word must appear; title and keyword hits rank above body hits. */
export function searchArticles(query: string, articles: HelpArticle[] = HELP_ARTICLES): HelpArticle[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return articles;
  const scored = articles.map((a) => {
    const title = a.title.toLowerCase();
    const keys = `${a.keywords.join(" ")} ${a.summary}`.toLowerCase();
    const body = blocksText(a.body).toLowerCase();
    let score = 0;
    for (const w of words) {
      if (title.includes(w)) score += 5;
      else if (keys.includes(w)) score += 3;
      else if (body.includes(w)) score += 1;
      else return { a, score: 0 };
    }
    return { a, score };
  });
  return scored.filter((s) => s.score > 0).sort((x, y) => y.score - x.score).map((s) => s.a);
}
