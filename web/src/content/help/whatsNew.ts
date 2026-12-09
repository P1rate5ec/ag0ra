/** "What's new" changelog, newest first. Plain, member-facing language; no engine names. */
export interface ChangeEntry { date: string; title: string; items: string[] }

export const WHATS_NEW: ChangeEntry[] = [
  {
    date: "2026-12-07",
    title: "Help, safety and account tools",
    items: [
      "A help centre with searchable articles, and a contact page that works even when you can't sign in.",
      "Follow your support requests under Settings.",
      "A status page that shows whether each part of Agora is up.",
      "Draft Terms of Service, Privacy policy and Community rules, published for review.",
      "Account security: two-factor sign-in, passkeys, recovery codes, signed-in devices and login alerts.",
      "Vault recovery with a recovery key or trusted contacts.",
      "Safety tools: mute, restrict, muted words and who can contact you.",
      "Notification quiet hours and pause all; text size, reduced motion, high contrast and French.",
    ],
  },
  {
    date: "2026-12-06",
    title: "Secure messages and reputation",
    items: [
      "Secure messages: messages encrypted on your device (not independently reviewed yet), with bring-your-own PGP keys.",
      "Reputation: ranks and awards, private unless you choose to show them.",
    ],
  },
  {
    date: "2026-12-05",
    title: "Connect your AI",
    items: [
      "Use Agora from the AI assistant you already have, with per-group permissions and approvals.",
      "Surveys and polls, and startups and business pages.",
    ],
  },
];
