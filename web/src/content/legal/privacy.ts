import { h, p, ul } from "../help/types";
import { COMPANY, type LegalDoc } from "./types";

export const PRIVACY: LegalDoc = {
  slug: "privacy",
  title: "Privacy policy",
  updated: "2026-12-09",
  intro: [
    p(`This policy explains how ${COMPANY} ("Agora", "we") handles your personal information, following the principles of Canada's Personal Information Protection and Electronic Documents Act (PIPEDA). Our short version: we collect the least we can, we never sell it, we don't show you tracking ads, and we don't train AI on your content.`),
  ],
  sections: [
    { id: "accountability", heading: "1. Who is responsible", body: [
      p("Agora is responsible for personal information under its control. Our privacy officer is accountable for this policy: [TBD by lawyer: privacy officer name, email and mailing address]."),
    ] },
    { id: "collect", heading: "2. What we collect", body: [
      ul(
        "Account: your email address, the name you choose, and, if you sign in with it, your ORCID iD.",
        "Age check: when you sign up we check once that you meet the minimum age. We do not store your date of birth, only that the check was passed (and whether you are an adult, so paid features can be limited).",
        "Profile: the research details you choose to add (fields, methods, topics, bio, questions, availability), each with its own visibility.",
        "Papers and works you choose to import from ORCID, OpenAlex and similar sources.",
        "What you post, send and share: posts, chat messages, group content, support requests.",
        "Connections, requests, groups and settings.",
        "Security records: signed-in devices described roughly (for example \"Firefox on Linux\"), sign-in times, and a keyed hash of network addresses where needed to stop abuse. We do not store raw IP addresses or full browser identifiers.",
        "Payments, if you use paid features: handled by our payment partners; we keep only what we need for records. [TBD by lawyer: payment data details.]",
      ),
      p("We do not collect your contacts, precise location, or advertising identifiers."),
    ] },
    { id: "why", heading: "3. Why we use it", body: [
      ul(
        "To run Agora: your account, profile, matching, connect requests, groups, chat, the feed and notifications.",
        "To keep Agora safe and secure: preventing abuse, handling reports and appeals, meeting legal obligations.",
        "To answer you when you contact us.",
        "To improve Agora, using aggregated or de-identified information.",
      ),
      p("We ask for your consent where it is needed and use information only for the purposes we told you about. You can withdraw consent at any time, subject to legal or contractual limits; we'll tell you what that changes."),
    ] },
    { id: "visibility", heading: "4. Who can see your information", body: [
      p("You choose who sees each profile field: everyone on Agora, your followers, your connections, or just you. Content in groups is visible to the group's members. Profiles of members under 18 are never shown to signed-out visitors or search engines."),
      p("We do not sell or rent personal information. We don't show tracking ads and don't share your information with advertisers or data brokers."),
    ] },
    { id: "ai", heading: "5. AI and your content", body: [
      ul(
        "We never use your content to train AI models.",
        "AI features are off by default for private content. If you switch them on, AI sees only what you allow.",
        "The AI providers we use process requests under zero-data-retention terms: they don't store your content or use it for training. [TBD by lawyer: list AI providers and confirm contract terms.]",
        "AI agents are always labelled, and can't take human-only actions for you.",
      ),
    ] },
    { id: "encryption", heading: "6. Encryption on your device", body: [
      p("Your Idea Vault and Secure messages are encrypted on your device, and the keys stay there, so Agora stores only ciphertext it is not designed to read. This encryption has not been independently reviewed yet; until it is, don't rely on it against a determined attacker, including someone who controls Agora's servers. This also means we can't recover it if you lose your keys; see Help for recovery options. Ordinary chat and group content is protected in transit and at rest but is not end-to-end encrypted."),
    ] },
    { id: "retention", heading: "7. How long we keep it", body: [
      ul(
        "Account and profile: while your account is open.",
        "Undelivered secure messages: deleted after a short period (14 days by default).",
        "Security records: [TBD by lawyer: retention period, e.g. 90 days].",
        "Support requests: while your account is open, or [TBD by lawyer: period] for signed-out requests.",
        "Backups: overwritten within [TBD by lawyer: period].",
      ),
      p("Some records may be kept longer where the law requires it (for example tax records for payments)."),
    ] },
    { id: "rights", heading: "8. Your rights and choices", body: [
      ul(
        "Access: download a copy of your data from Settings, or ask us for it.",
        "Correction: edit your profile at any time, or ask us to correct information.",
        "Deletion: delete your account from Settings. You have a 30-day grace period to change your mind; after that your account and content are permanently deleted, apart from what the law requires us to keep.",
        "Withdraw consent: switch off optional features such as AI or imports at any time.",
        "Complaints: contact our privacy officer; you can also complain to the Office of the Privacy Commissioner of Canada.",
      ),
      p("Make a request from the [contact page](/contact) (choose \"A privacy or legal request\"). We answer within 30 days."),
    ] },
    { id: "safeguards", heading: "9. Safeguards and breaches", body: [
      p("We protect information with security measures suited to its sensitivity: encryption, access controls, two-factor sign-in for staff, and least-privilege access. If a breach creates a real risk of significant harm, we will notify you and the Privacy Commissioner as the law requires, and keep a record of every breach. [TBD by lawyer: breach notification procedure.]"),
    ] },
    { id: "cross-border", heading: "10. Where your information is processed", body: [
      p("Agora and its service providers may process information outside your province or outside Canada, where it may be subject to local law. Our sub-processors are: [TBD by lawyer: list sub-processors (hosting, email, AI providers, payment partners) and their countries]."),
    ] },
    { id: "minors", heading: "11. Members under 18", body: [
      p("Members aged 13 to 17 get protective defaults: adults who don't share a group with them can't send them connect requests, and their profiles aren't shown to signed-out visitors or search engines. They can't use paid, payment, escrow, deal, contract or payout features. [TBD by lawyer: parental rights and consent for minors.]"),
    ] },
    { id: "quebec", heading: "12. Quebec residents", body: [
      p("For Quebec residents, we apply Quebec's Act respecting the protection of personal information in the private sector (as amended by Law 25): privacy by default, a person in charge of the protection of personal information, privacy impact assessments before transferring information outside Quebec, and the right to data portability. [TBD by lawyer: Law 25 specifics, French-language version of this policy, identity of the person in charge.]"),
    ] },
    { id: "waitlist", heading: "13. The waitlist", body: [
      p("Before Agora opens, anyone can join its waitlist from the home page, without an account. This section covers only the waitlist; the rest of this policy applies once you have an account."),
      h("What we collect"),
      ul(
        "Your email address.",
        "Your field of research, chosen from a list, or a few words of your own if you choose \"another field\".",
        "A record of your consent: the exact wording you agreed to and its version, the language it was shown in, the sender named in it, when you agreed and when you confirmed.",
        "To limit abuse, a keyed hash of your network address and of your email address is kept for about a minute. It is never stored with your sign-up, and we do not store your IP address.",
      ),
      h("Why we use it"),
      p("Only to confirm your address and then to write to you about Agora opening and to invite you to join. We do not use it for anything else, we do not sell or share it, and we do not use it for advertising."),
      h("Confirmation, deletion and unsubscribing"),
      ul(
        "Nothing is on the list until you confirm: we send one message with a link. If you don't confirm within 14 days, your address and your sign-up are deleted.",
        "Every message has an unsubscribe link. Using it deletes your address straight away; we keep only an anonymous count of unsubscribes.",
        "The message is sent through our email service provider (see section 10).",
        "How long we keep confirmed addresses after Agora opens: [TBD by lawyer: retention period for confirmed waitlist addresses].",
      ),
      h("Questions and requests"),
      p("Lost the email, or want your address removed or a copy of what we hold? Write to the contact shown next to the waitlist form and in every waitlist message, or use the [contact page](/contact) (choose \"A privacy or legal request\"). Our privacy officer is named in section 1: [TBD by lawyer: privacy officer name, email and mailing address]."),
    ] },
    { id: "changes", heading: "14. Changes", body: [
      h("Updates to this policy"),
      p("We will give notice in the app before material changes take effect. The date at the top shows the latest version."),
    ] },
  ],
};
