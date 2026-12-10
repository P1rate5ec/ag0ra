/** "What's new" changelog, newest first. Plain, member-facing language; no engine names. */
/** An item about a feature of `module` is listed only while that module is on (GET /v1/features). */
export type ChangeItem = string | { text: string; module: string };
export interface ChangeEntry { date: string; title: string; items: ChangeItem[] }
export const itemText = (i: ChangeItem): string => (typeof i === "string" ? i : i.text);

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
      { text: "Vault recovery with a recovery key or trusted contacts.", module: "vault" },
      "Safety tools: mute, restrict, muted words and who can contact you.",
      "Notification quiet hours and pause all; text size, reduced motion, high contrast and French.",
    ],
  },
  {
    date: "2026-12-06",
    title: "Secure messages and reputation",
    items: [
      { text: "Secure messages: messages encrypted on your device (not independently reviewed yet), with bring-your-own PGP keys.", module: "securemsg" },
      { text: "Reputation: ranks and awards, private unless you choose to show them.", module: "reputation" },
    ],
  },
  {
    date: "2026-12-05",
    title: "Connect your AI",
    items: [
      { text: "Use Agora from the AI assistant you already have, with per-group permissions and approvals.", module: "byoagent" },
      { text: "Surveys and polls.", module: "surveys" },
      { text: "Startups and business pages.", module: "business" },
    ],
  },
];
