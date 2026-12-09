"use client";
import Link from "next/link";
import { AgoraMark } from "@/components/AgoraMark";
import { Glyph } from "@/components/Glyph";
import { LanguageSwitch } from "@/components/a11y/LanguageSwitch";
import { LegalFooter } from "@/components/help/LegalFooter";
import { MOTTO, MOTTO_EN } from "@/components/ui";
import { GLYPHS } from "@/lib/glyphs";
import { useLang } from "@/lib/i18n";
import { WaitlistForm } from "./WaitlistForm";
import { WORDS } from "./wording";

const MOTTO_FR = "Le libre marché des idées";

/** The public landing page for signed-out visitors: what Agora is, honestly, and the waitlist. */
export function Landing() {
  const [lang] = useLang();
  const w = WORDS[lang];
  const mottoTr = lang === "fr" ? MOTTO_FR : MOTTO_EN;
  return (
    <div className="landing">
      <a href="#waitlist" className="skip-link">{w.skip}</a>
      <header className="landing-top">
        <span className="brand"><AgoraMark size={26} title="" className="mark" /><span className="word">Agora</span></span>
        <span className="row">
          <span className="lbl hide-sm">{w.private}</span>
          <LanguageSwitch />
          <Link href="/signin" className="btn btn-sm">{w.signIn}</Link>
        </span>
      </header>
      <main>
        <section className="landing-hero" aria-labelledby="landing-title">
          <div className="wm" lang="ja" aria-hidden="true">{GLYPHS.star.kanji}</div>
          <div className="rule" aria-hidden="true">
            <span className="rule-label" data-n="01" data-label="Agora" />
            <span className="line" />
            <span className="rule-glyph"><Glyph k="star" size="lg" /></span>
          </div>
          <div className="landing-title">
            <AgoraMark size={104} title="" className="mark" />
            <h1 id="landing-title" className="display">{w.title}</h1>
          </div>
          <div className="motto">
            <p className="motto-jp" lang="ja">{MOTTO}</p>
            <p className="en">{mottoTr}.</p>
          </div>
          <p className="lead">{w.lead}</p>
          <p className="landing-intro">{w.intro}</p>
        </section>
        <section aria-labelledby="landing-how" className="landing-how">
          <h2 id="landing-how">{w.howTitle}</h2>
          <ul className="cells">
            {w.how.map(([title, body]) => (
              <li key={title}><h3 className="v">{title}</h3><p className="small muted">{body}</p></li>
            ))}
          </ul>
        </section>
        <section id="waitlist" aria-labelledby="waitlist-title" className="landing-panel landing-waitlist stack" tabIndex={-1}>
          <h2 id="waitlist-title">{w.formTitle}</h2>
          <WaitlistForm />
        </section>
      </main>
      <footer className="landing-foot">
        <span className="row"><AgoraMark size={18} title="" className="mark" /><span className="motto-sm" lang="ja">{MOTTO}</span><span className="small en">{mottoTr}</span></span>
        <LegalFooter />
      </footer>
    </div>
  );
}
