import { GLYPHS, type GlyphName } from "@/lib/glyphs";

export type GlyphSize = "sm" | "md" | "lg" | "xl";

/**
 * A typographic icon: one kanji set in the surrounding text colour, no box, no fill (the glyph IS the icon).
 * Decorative by default (aria-hidden). Pass `label` when the glyph carries meaning on its own: it becomes
 * visually hidden text for screen readers and a hover title. Glyphs accompany words; they never replace a text button.
 */
export function Glyph({ k, size = "md", label, className }: { k: GlyphName; size?: GlyphSize; label?: string; className?: string }) {
  const g = GLYPHS[k];
  const cls = `glyph glyph-${size}${className ? ` ${className}` : ""}`;
  if (!label) {
    return <span className={cls} lang="ja" aria-hidden="true" data-glyph={k}>{g.kanji}</span>;
  }
  return (
    <span className={cls} title={`${g.kanji}: ${g.en}`} data-glyph={k}>
      <span lang="ja" aria-hidden="true">{g.kanji}</span>
      <span className="sr-only">{label}</span>
    </span>
  );
}
