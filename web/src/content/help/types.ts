/**
 * Structured page content for help articles and legal drafts (no markdown dependency).
 * Inline text supports `[label](/path)` links; `[TBD ...]` placeholders are highlighted when rendered.
 */
export type Block =
  | { kind: "p"; text: string }
  | { kind: "h"; text: string }
  | { kind: "ul"; items: string[] }
  | { kind: "ol"; items: string[] }
  | { kind: "note"; text: string };

export const p = (text: string): Block => ({ kind: "p", text });
export const h = (text: string): Block => ({ kind: "h", text });
export const ul = (...items: string[]): Block => ({ kind: "ul", items });
export const ol = (...items: string[]): Block => ({ kind: "ol", items });
export const note = (text: string): Block => ({ kind: "note", text });

export interface HelpArticle {
  slug: string;
  title: string;
  summary: string;
  /** Extra words people might search for. */
  keywords: string[];
  body: Block[];
}

/** Plain text of a block list, for search. */
export function blocksText(blocks: Block[]): string {
  return blocks.map((b) => ("text" in b ? b.text : b.items.join(" "))).join(" ").replace(/\[([^\]]+)\]\([^)]+\)/g, "$1");
}
