import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { GLYPHS, GROUP_GLYPHS, ROUTE_GLYPHS, STATUS_GLYPHS, glyphForPath, statusGlyph } from "../glyphs";
import { FEATURES, NAV_GROUPS } from "../features";
import { MAIN_NAV } from "../nav";
import { Glyph } from "@/components/Glyph";
import { EmptyState, StatusTag } from "@/components/ui";

const source = JSON.parse(readFileSync(path.resolve(import.meta.dirname, "../../../../infra/branding/glyphs.json"), "utf8"));

describe("glyph map", () => {
  it("matches infra/branding/glyphs.json (run infra/branding/scripts/gen-glyphs.mjs after editing it)", () => {
    const fromTs = Object.fromEntries(Object.entries(GLYPHS).map(([k, g]) => [k, { kanji: g.kanji, en: g.en }]));
    expect(fromTs).toEqual(source.glyphs);
    expect(ROUTE_GLYPHS).toEqual(source.routes);
    expect(GROUP_GLYPHS).toEqual(source.groups);
    expect(STATUS_GLYPHS).toEqual(source.status);
  });

  it("uses each kanji once, one character each", () => {
    const ks = Object.values(GLYPHS).map((g) => g.kanji);
    expect(new Set(ks).size).toBe(ks.length);
    for (const k of ks) expect([...k]).toHaveLength(1);
  });

  it("covers every main nav item, tool and tools group", () => {
    for (const n of MAIN_NAV) expect(ROUTE_GLYPHS[n.href], n.href).toBeDefined();
    for (const f of FEATURES) expect(ROUTE_GLYPHS[`/${f.slug}`], f.slug).toBeDefined();
    for (const g of NAV_GROUPS) expect(GROUP_GLYPHS[g], g).toBeDefined();
  });

  it("resolves nested paths and status words", () => {
    expect(glyphForPath("/escrow/d1")).toBe("deposit");
    expect(glyphForPath("/nowhere")).toBeUndefined();
    expect(statusGlyph("Pending")).toBe("wait");
    expect(statusGlyph("whatever")).toBeUndefined();
    expect(statusGlyph(3)).toBeUndefined();
  });
});

describe("Glyph", () => {
  it("is decorative by default and inherits colour", () => {
    const { container } = render(<Glyph k="seek" />);
    const el = container.querySelector(".glyph")!;
    expect(el).toHaveAttribute("aria-hidden", "true");
    expect(el).toHaveAttribute("lang", "ja");
    expect(el.textContent).toBe("探");
    expect(el.getAttribute("style")).toBeNull();
  });

  it("gives a labelled glyph an accessible name and a title", () => {
    render(<Glyph k="key" label="Privacy" size="lg" />);
    expect(screen.getByText("Privacy")).toHaveClass("sr-only");
    expect(screen.getByTitle("鍵: key")).toHaveClass("glyph-lg");
  });

  it("prefixes known statuses and shows an empty state with a faint kanji", () => {
    const { container } = render(<><StatusTag status="pending" /><StatusTag status="odd_one" /><EmptyState /></>);
    expect(screen.getByText("pending").textContent).toBe("待pending");
    expect(screen.getByText("odd one").querySelector(".glyph")).toBeNull();
    expect(container.querySelector(".empty-glyph")?.textContent).toBe("空");
    expect(screen.getByText("Nothing here yet.")).toBeInTheDocument();
  });
});

describe("glyph contrast", () => {
  const css = readFileSync(path.resolve(import.meta.dirname, "../../app/globals.css"), "utf8");
  const hex = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  const lum = (c: number[]) => {
    const [r, g, b] = c.map((v) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; });
    return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
  };
  const ratio = (a: number[], b: number[]) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x! + 0.05) / (y! + 0.05); };
  const pct = Number(/--glyph-dim: color-mix\(in srgb, var\(--text\) (\d+)%, var\(--bg\)\)/.exec(css)?.[1]);
  const themes = ['[data-theme="light"]', '[data-theme="dark"]', '[data-theme="sumi"]'].map((sel) => {
    const block = css.slice(css.indexOf(`:root${sel}`)).split("}")[0]!;
    const v = (name: string) => hex(new RegExp(`--${name}: (#[0-9a-f]{6})`).exec(block)![1]!);
    return { sel, bg: v("bg"), text: v("text"), muted: v("muted") };
  });

  it("keeps dim glyphs >= 3:1 and dim text >= 4.5:1 on every theme", () => {
    expect(pct).toBeGreaterThan(0);
    for (const t of themes) {
      const dim = t.text.map((c, i) => Math.round((c * pct + t.bg[i]! * (100 - pct)) / 100));
      expect(ratio(dim, t.bg), `${t.sel} glyph-dim`).toBeGreaterThanOrEqual(3);
      expect(ratio(t.muted, t.bg), `${t.sel} muted`).toBeGreaterThanOrEqual(4.5);
    }
  });
});
