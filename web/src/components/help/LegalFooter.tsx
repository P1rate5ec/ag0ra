import Link from "next/link";

export const LEGAL_LINKS = [
  { href: "/help", label: "Help" },
  { href: "/contact", label: "Contact" },
  { href: "/status", label: "Status" },
  { href: "/terms", label: "Terms" },
  { href: "/privacy", label: "Privacy" },
  { href: "/rules", label: "Community rules" },
  { href: "/licences", label: "Source code" },
] as const;

/** Footer links to help, contact, status, the legal pages and the source-code offer (AGPL, third-pass N20). Mount in the app shell and on the sign-in page. */
export function LegalFooter({ className = "" }: { className?: string }) {
  return (
    <nav aria-label="Help and legal" className={`legal-footer small ${className}`.trim()}>
      <ul className="row" style={{ listStyle: "none", padding: 0, margin: 0 }}>
        {LEGAL_LINKS.map((l) => (
          <li key={l.href}><Link className="muted" href={l.href}>{l.label}</Link></li>
        ))}
      </ul>
    </nav>
  );
}
