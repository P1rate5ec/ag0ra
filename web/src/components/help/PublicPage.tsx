import Link from "next/link";
import type { ReactNode } from "react";
import { AgoraMark } from "@/components/AgoraMark";
import { MOTTO, MOTTO_EN } from "@/components/ui";
import { LegalFooter } from "./LegalFooter";

/**
 * Frame for pages that work signed out (help, contact, status, legal): Agora's landing header and footer, no
 * signed-in shell. Uses the landing classes from globals.css so it matches the sign-in page.
 */
export function PublicPage({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="landing">
      <a href="#public-main" className="sr-only">Skip to content</a>
      <header className="landing-top">
        <Link href="/" className="brand" aria-label="Agora home">
          <AgoraMark size={26} title="" className="mark" /><span className="word">Agora</span>
        </Link>
        <nav aria-label="Help" className="row small">
          <Link href="/help">Help</Link>
          <Link href="/status">Status</Link>
          <Link href="/signin" className="btn btn-sm">Sign in</Link>
        </nav>
      </header>
      <main id="public-main" className="stack" style={{ maxWidth: 760, padding: "var(--space-6) 0" }}>
        <span className="lbl">{label}</span>
        {children}
      </main>
      <footer className="landing-foot">
        <span className="row"><AgoraMark size={18} title="" className="mark" /><span className="motto-sm" lang="ja">{MOTTO}</span><span className="small en">{MOTTO_EN}</span></span>
        <LegalFooter />
      </footer>
    </div>
  );
}
