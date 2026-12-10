/**
 * Structured page content for help articles and legal drafts (no markdown dependency).
 * Inline text supports `[label](/path)` links; `[TBD ...]` placeholders are highlighted when rendered.
 */
export type Block = (
  | { kind: "p"; text: string }
  | { kind: "h"; text: string }
  | { kind: "ul"; items: string[] }
  | { kind: "ol"; items: string[] }
  | { kind: "note"; text: string }
) & {
  /** Shown only while this backend module is on (GET /v1/features): a switched-off feature is never described. */
  module?: string;
};

export const p = (text: string): Block => ({ kind: "p", text });
export const h = (text: string): Block => ({ kind: "h", text });
export const ul = (...items: string[]): Block => ({ kind: "ul", items });
export const ol = (...items: string[]): Block => ({ kind: "ol", items });
export const note = (text: string): Block => ({ kind: "note", text });
/** Blocks about a feature of `module`: shown only while that module is on. */
export const only = (module: string, ...blocks: Block[]): Block[] => blocks.map((b) => ({ ...b, module }));

/** The blocks a reader may see, given which modules are on. */
export function releasedBlocks(blocks: Block[], isOn: (module: string) => boolean): Block[] {
  return blocks.filter((b) => !b.module || isOn(b.module));
}

export interface HelpArticle {
  slug: string;
  title: string;
  summary: string;
  /** Extra words people might search for. */
  keywords: string[];
  body: Block[];
  /** The whole article is about this module's feature: listed and shown only while it is on. */
  module?: string;
}

/** Plain text of a block list, for search. */
export function blocksText(blocks: Block[]): string {
  return blocks.map((b) => ("text" in b ? b.text : b.items.join(" "))).join(" ").replace(/\[([^\]]+)\]\([^)]+\)/g, "$1");
}
