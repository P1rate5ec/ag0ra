import type { Metadata } from "next";
import Link from "next/link";
import { ContactForm } from "@/components/help/ContactForm";
import { PublicPage } from "@/components/help/PublicPage";

export const metadata: Metadata = { title: "Contact us", description: "Get help from a person at Agora." };

export default function ContactPage() {
  return (
    <PublicPage label="Contact">
      <h1>Contact us</h1>
      <p className="lead">A person reads every message. Many answers are already in the <Link href="/help">help centre</Link>.</p>
      <ContactForm />
      <p className="small muted">Is something not working for everyone? Check the <Link href="/status">status page</Link>.</p>
    </PublicPage>
  );
}
