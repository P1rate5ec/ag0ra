"use client";
import { useState } from "react";
import { FEATURES, NAV_GROUPS, PLANNED } from "@/lib/features";
import { GROUP_GLYPHS, ROUTE_GLYPHS } from "@/lib/glyphs";
import { EmptyState, GlyphColumns, PageHeader } from "@/components/ui";
import { Glyph } from "@/components/Glyph";
import { PreviewTag } from "@/components/FeatureScreen";
import { useFeatures } from "@/lib/useFeatures";
import { channelOf, isEnabled, releaseLabel } from "@/lib/release";

/** Searchable list of the tools this member may use (GET /v1/features), grouped, as ryoku-style glyph columns, each
 * labelled with its release state (Labs, Alpha, Beta). Tools that are not released are not listed (Kimi Phase 2 item 10). */
export default function AllTools() {
  const [q, setQ] = useState("");
  const features = useFeatures();
  const match = (s: string) => s.toLowerCase().includes(q.trim().toLowerCase());
  const sections = NAV_GROUPS.map((g) => ({
    g,
    live: FEATURES.filter((f) => f.group === g && isEnabled(features.data, f.module) && (match(f.label) || match(f.description))),
    planned: PLANNED.filter((p) => p.group === g && match(p.label)),
  })).filter((s) => s.live.length || s.planned.length);
  return (
    <>
      <PageHeader title="All tools" subtitle="Everything Agora can do, grouped. Search by name or description." actions={<PreviewTag />} />
      <div className="field tools-search">
        <label htmlFor="tool-search">Search tools</label>
        <input id="tool-search" type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. vault, votes, wallet" />
      </div>
      {sections.length === 0 && <EmptyState k="search" text="No tool matches that search." />}
      {sections.map(({ g, live, planned }) => {
        const gk = GROUP_GLYPHS[g];
        return (
          <section key={g} aria-labelledby={`g-${g}`} className="gcols-section">
            <h2 id={`g-${g}`}>{gk && <Glyph k={gk} />}{g}</h2>
            <GlyphColumns label={g} items={[
              ...live.map((f) => {
                const stage = releaseLabel(channelOf(features.data, f.module));
                return { k: ROUTE_GLYPHS[`/${f.slug}`] ?? gk ?? "tool", title: f.label, href: `/${f.slug}`,
                  body: stage ? <><span className="tag tag-stage" data-stage={stage.toLowerCase()}>{stage}</span> {f.description}</> : f.description };
              }),
              ...planned.map((p) => ({ k: gk ?? "tool", title: p.label, body: <span className="tag">planned</span> })),
            ]} />
          </section>
        );
      })}
    </>
  );
}
