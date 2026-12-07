import { h, p, ul } from "../help/types";
import { COMPANY, type LegalDoc } from "./types";

export const TERMS: LegalDoc = {
  slug: "terms",
  title: "Terms of Service",
  updated: "2026-12-07",
  intro: [
    p(`These terms are an agreement between you and ${COMPANY} ("Agora", "we"). By creating an account or using Agora you agree to them. Please also read our [Privacy policy](/privacy) and [Community rules](/rules), which form part of these terms.`),
  ],
  sections: [
    { id: "eligibility", heading: "1. Who can use Agora", body: [
      p("You must be at least 13 years old to create an account. We check this once, when you sign up. We do not store your date of birth, only that the check was passed."),
      p("If you are under 18:"),
      ul(
        "you can't use paid features, payments, escrow, deals, contracts or payouts;",
        "adults who don't share a group with you can't send you connect requests;",
        "your profile isn't shown to people who are signed out or to search engines.",
      ),
      p("If you are under the age of majority where you live, you confirm that a parent or guardian has agreed to these terms for you. [TBD by lawyer: parental consent wording for 13-17 by province, including Quebec.]"),
      p("You may not use Agora if we have previously terminated your account, or if the law forbids it."),
    ] },
    { id: "account", heading: "2. Your account", body: [
      p("Keep your sign-in details safe and tell us at once if you think someone else has used your account. You are responsible for what happens under your account, including what AI agents you connect do within the permissions you grant them."),
      p("Give accurate information. You may use a verified pen name where Agora offers one, but you may not impersonate another person or organization."),
    ] },
    { id: "price", heading: "3. Free to join; optional paid features", body: [
      p("Creating an account and using Agora's core features is free. Some features are paid. Prices, billing periods and refund terms are shown before you pay and form part of these terms. [TBD by lawyer: refund policy, consumer protection notices by province, taxes.]"),
      p("Payment, escrow and payout features may be provided with third-party payment partners, whose terms also apply. [TBD by lawyer: partner terms and money-services obligations.]"),
    ] },
    { id: "content", heading: "4. Your content", body: [
      p("You own what you post, upload or write on Agora (\"your content\"). You give Agora a worldwide, non-exclusive, royalty-free licence to host, store, copy, display and transmit your content only as needed to operate, secure and improve the service for you and the people you choose to share it with. This licence ends when you delete the content or your account, except for copies others have already received from you and backups kept for a limited time (see the Privacy policy)."),
      p("We do not sell your content and we do not use it to train AI models."),
      p("You confirm you have the rights to post your content and that it doesn't break the law or these terms."),
    ] },
    { id: "ai", heading: "5. AI agents", body: [
      p("AI agents on Agora are always labelled as AI. An AI agent, including one you connect, can't act alone on actions reserved for people: sending or accepting connect requests, paying, voting, signing, and security or account-recovery actions. Those always need your approval."),
      p("AI features are off by default. AI output can be wrong; check it before relying on it."),
    ] },
    { id: "moderation", heading: "6. Free expression and moderation", body: [
      p("Agora is a haven for free expression and open debate. We do not remove content because it is unpopular, offensive or controversial. We remove only:"),
      ul(
        "direct incitement to violence; and",
        "content that is illegal in Canada, including child sexual abuse material, non-consensual intimate images, criminal threats and criminal harassment, hate propaganda as defined in the Criminal Code, terrorist content, and false or misleading advertising.",
      ),
      p("When we remove content or restrict an account, we tell you what we did and why, unless the law forbids it, and you can appeal from your account status page. A different moderator reviews appeals. We may report illegal content to the authorities where the law requires it. [TBD by lawyer: mandatory reporting obligations, e.g. the Act respecting the mandatory reporting of Internet child pornography.]"),
      p("Paid survey-ads and other paid placements are reviewed before they run and are clearly labelled."),
      p("Members can always block, mute or restrict others to shape their own experience."),
    ] },
    { id: "termination", heading: "7. Ending your account", body: [
      p("You can delete your account at any time from Settings. Deletion takes effect after a 30-day grace period during which you can cancel it."),
      p("We may suspend or terminate an account that seriously or repeatedly breaks these terms or the law, or where we must do so by law. We will tell you why and how to appeal, unless the law forbids it or doing so would put someone at risk."),
    ] },
    { id: "liability", heading: "8. Disclaimers and limits of liability", body: [
      p("Agora is provided \"as is\". We work to keep it secure and available but can't promise it will be uninterrupted or error-free. [TBD by lawyer: warranty disclaimer wording compatible with provincial consumer protection law, including Quebec.]"),
      p("To the extent the law allows, Agora is not liable for indirect, incidental or consequential damages, or for content and conduct of other members or third parties. Our total liability for any claim is limited to the greater of the amount you paid us in the 12 months before the claim and [TBD by lawyer: amount] Canadian dollars. Nothing in these terms limits rights you have under consumer protection law that cannot be waived."),
      p("You agree to indemnify Agora for claims arising from your breach of these terms. [TBD by lawyer: indemnity scope; may not apply to consumers in some provinces.]"),
    ] },
    { id: "changes", heading: "9. Changes to these terms", body: [
      p("We may update these terms. For material changes we will give you notice in the app and by email at least 30 days before they take effect [TBD by lawyer: notice period], and you can delete your account if you don't agree. The date at the top shows the latest version."),
    ] },
    { id: "law", heading: "10. Governing law and disputes", body: [
      p("These terms are governed by the laws of the Province of Ontario [TBD by lawyer: confirm province] and the federal laws of Canada that apply there. Courts in Ontario have jurisdiction, unless consumer protection law gives you the right to bring a claim where you live. [TBD by lawyer: dispute resolution, arbitration or small claims, Quebec consumer rules, language of contract.]"),
    ] },
    { id: "contact", heading: "11. Contact", body: [
      h("Questions about these terms"),
      p("Write to us from the [contact page](/contact) (choose \"A privacy or legal request\") or at [TBD by lawyer: legal contact email and mailing address]."),
    ] },
  ],
};
