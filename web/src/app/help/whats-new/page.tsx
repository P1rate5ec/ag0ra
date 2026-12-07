import type { Metadata } from "next";
import { WHATS_NEW } from "@/content/help/whatsNew";
import { PublicPage } from "@/components/help/PublicPage";

export const metadata: Metadata = { title: "What's new", description: "Recent changes to Agora." };

export default function WhatsNewPage() {
  return (
    <PublicPage label="What's new">
      <h1>What’s new</h1>
      <p className="lead">Recent changes to Agora, newest first.</p>
      {WHATS_NEW.map((e) => (
        <section key={e.date} className="card stack" aria-labelledby={`wn-${e.date}`}>
          <p className="small muted" style={{ margin: 0 }}><time dateTime={e.date}>{e.date}</time></p>
          <h2 id={`wn-${e.date}`} style={{ margin: 0 }}>{e.title}</h2>
          <ul style={{ margin: 0 }}>{e.items.map((it) => <li key={it}>{it}</li>)}</ul>
        </section>
      ))}
    </PublicPage>
  );
}
