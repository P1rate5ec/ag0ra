import Link from "next/link";
import type { ReactNode } from "react";
import type { Block } from "@/content/help/types";

const TOKEN = /\[([^\]]+)\]\(([^)\s]+)\)|\[(TBD[^\]]*)\]/g;

/** Inline text: `[label](/path)` becomes a link (site-relative paths only), `[TBD ...]` is highlighted. No HTML. */
export function InlineText({ text }: { text: string }) {
  const out: ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(TOKEN)) {
    const i = m.index ?? 0;
    if (i > last) out.push(text.slice(last, i));
    if (m[3]) out.push(<mark key={i} className="tbd" style={{ background: "color-mix(in srgb, var(--orange) 28%, transparent)", color: "inherit" }}>[{m[3]}]</mark>);
    else if (m[2]?.startsWith("/")) out.push(<Link key={i} href={m[2]}>{m[1]}</Link>);
    else out.push(m[1]);
    last = i + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return <>{out}</>;
}

export function Blocks({ blocks, level = 2 }: { blocks: Block[]; level?: 2 | 3 }) {
  const H = level === 2 ? "h2" : "h3";
  return (
    <>
      {blocks.map((b, i) => {
        switch (b.kind) {
          case "p": return <p key={i}><InlineText text={b.text} /></p>;
          case "h": return <H key={i}>{b.text}</H>;
          case "note": return <p key={i} className="alert"><InlineText text={b.text} /></p>;
          case "ul": return <ul key={i}>{b.items.map((t, j) => <li key={j}><InlineText text={t} /></li>)}</ul>;
          case "ol": return <ol key={i}>{b.items.map((t, j) => <li key={j}><InlineText text={t} /></li>)}</ol>;
        }
      })}
    </>
  );
}
