/**
 * Feature registry: one entry per locked feature with a backend module. Drives the grouped nav, the searchable
 * "All tools" page (/tools) and the generic FeatureScreen (src/components/FeatureScreen.tsx), which renders each
 * section as a list (GET) with an optional create form (POST) and per-item actions.
 *
 * Paths are relative to /v1 and may contain `{group_id}` (filled from the group picker when `needsGroup`) and
 * `{id}` in item actions (the item's `id`, or `itemKey`). Matched to each module's router.py on 2026-12-05.
 */
import { WAVE2_FEATURES } from "./features-wave2";

export type NavGroup = "Discover" | "Groups" | "Research tools" | "Trust and deals" | "AI" | "Publishing" | "Settings";
export const NAV_GROUPS: NavGroup[] = ["Discover", "Groups", "Research tools", "Trust and deals", "AI", "Publishing", "Settings"];

/**
 * `file-sha256`: the user picks a file; the browser sends its SHA-256 (hex) computed with SubtleCrypto (the file never
 * leaves the device). `key-b64`: a random 32-byte key generated in the browser, sent base64 and shown once so the user
 * can keep it (not rendered; filled by a `file-sha256` field's `encryptKeyField` when set). `json`: a textarea parsed
 * as JSON. `group`: one of the user's groups (sends its id). `admin-key`: an X25519 public key (pasted, or generated in
 * the browser) sent as `[{user_id: <me>, public_key}]`. `installs`: the workspace field and tool-bundle picker
 * (src/components/WorkspaceInstalls.tsx); its value is spread into the body as fields, bundles, tools,
 * with_optional and tiers (nothing is sent when nothing is picked).
 * `person`: pick one of your connections by name (or paste a member id); sends the user id.
 * `multi`: tick any of `options`; sends the ticked values as a list.
 */
export type FieldType = "text" | "textarea" | "number" | "select" | "checkbox" | "list" | "date" | "file-sha256" | "key-b64" | "json"
  | "group" | "admin-key" | "installs" | "person" | "multi";
export interface Field {
  name: string;
  label: string;
  type?: FieldType;
  options?: string[];
  required?: boolean;
  hint?: string;
  /** Static value always sent (not rendered). */
  fixed?: unknown;
  /** Initial value of the input (text, textarea, json, number). */
  initial?: string;
  /** file-sha256: encrypt the file in the browser (AES-256-GCM), hash the ciphertext, offer it as a download and put
   * the key (base64) in this field. */
  encryptKeyField?: string;
  /** Send the value wrapped as `{[wrapKey]: value}`. */
  wrapKey?: string;
  /** select: load the options at runtime from this GET (relative to /v1): `key` names an array (or a single string)
   * in the response, `value`/`label` the item keys. `options` is the fallback. */
  optionsFrom?: { path: string; key: string; value?: string; label?: string };
  /** person: also offer "Me" at the top of the list. */
  includeMe?: boolean;
  /** Value the contract test (and docs) use for this field; defaults to a value derived from the type. */
  example?: unknown;
}
export interface ItemAction {
  label: string;
  method?: "GET" | "POST" | "DELETE" | "PUT" | "PATCH";
  /** Open this field of the response (an https URL) in a new tab, e.g. a video room. */
  openUrl?: string;
  path: string; // may contain {id}
  body?: Record<string, unknown>;
  /** Ask for a free-text value sent as this body key. */
  prompt?: { key: string; label: string };
  danger?: boolean;
  /** Only show the button while the item's `key` holds one of `values` (e.g. a status), so it never answers 409. */
  showIf?: { key: string; values: (string | boolean | null)[] };
}
export interface Section {
  title: string;
  list?: string;
  /** Wraps a single object response for display instead of a list. */
  single?: boolean;
  /** Dedicated section body instead of the generic list. */
  component?: "anomaly-matches";
  titleKeys?: string[];
  metaKeys?: string[];
  /** Key of the list item that fills `{id}` in item actions (default "id"; e.g. "invite_id"). */
  itemKey?: string;
  /** The list answers an object: show this key of it as the list (an object = one item, null = none). */
  itemsKey?: string;
  actions?: ItemAction[];
  create?: { label: string; path: string; fields: Field[]; method?: "POST" | "PUT" };
}
export interface Feature {
  slug: string;
  label: string;
  group: NavGroup;
  module: string;
  description: string;
  /** "Not legal advice" style notices the backend states. */
  notices?: string[];
  needsGroup?: boolean;
  /** Module ships behind AGORA_FLAG_*: a 404 "feature not enabled" hides it. */
  flagged?: boolean;
  /** Show the "Get a second opinion" button with this context kind. */
  secondOpinion?: string;
  /** Dedicated page instead of the generic screen. */
  custom?: boolean;
  sections: Section[];
}

const T = ["title", "name", "text", "identifier", "kind"];
// Buttons only where the API accepts them (review 736d350 #20: buttons showed regardless of status and 409'd).
const OPEN = { key: "status", values: ["open"] };
const LIVE_ENTRY = { key: "status", values: ["unconfirmed", "confirmed", "disputed"] };
const PENDING = { key: "status", values: ["pending"] };

const WAVE1_FEATURES: Feature[] = [
  {
    slug: "vault", label: "Idea Vault", group: "Trust and deals", module: "vault", custom: true,
    description: "Ideas encrypted on your device, with proof of priority. Encryption happens in your browser (not independently reviewed yet).",
    notices: ["A timestamp proves existence, it is not a patent and not legal advice."], sections: [],
  },
  {
    slug: "seals", label: "Seals", group: "Trust and deals", module: "seal",
    description: "Hash-only timestamps that prove a file existed no later than a given time.",
    notices: ["A seal is evidence of existence, not a patent and not legal advice."],
    sections: [{ title: "My seals", list: "/seal/mine", titleKeys: ["kind"], metaKeys: ["released", "sha256", "created_at"] }],
  },
  {
    slug: "ip-registry", label: "IP registry", group: "Trust and deals", module: "ipregistry",
    description: "Timestamped records of who contributed what, with a licence.",
    notices: ["Not legal advice and not a patent. A record documents contributions; it does not grant rights."],
    sections: [
      {
        title: "My records", list: "/ipregistry/records", titleKeys: T, metaKeys: ["kind", "license", "visibility"],
        create: { label: "New record", path: "/ipregistry/records", fields: [
          { name: "kind", label: "Kind", type: "select", options: ["idea", "dataset", "code", "result"], required: true },
          { name: "title", label: "Title", required: true },
          { name: "description", label: "Description", type: "textarea" },
          { name: "sha256", label: "The work (a file)", type: "file-sha256", required: true, hint: "Only its SHA-256 fingerprint is sent; the file stays on your device." },
          { name: "license", label: "Licence", type: "select", options: ["CC-BY-4.0", "CC0-1.0", "MIT", "Apache-2.0"], required: true },
          { name: "visibility", label: "Visibility", type: "select", options: ["private", "public"] },
        ] },
      },
      { title: "Public registry", list: "/ipregistry/public", titleKeys: T, metaKeys: ["kind", "license"] },
    ],
  },
  {
    slug: "missing-piece", label: "Missing Piece", group: "Research tools", module: "missingpiece",
    description: "Post a blocker; people with the skill are pinged. Answer requests in your inbox.",
    sections: [
      {
        title: "My requests", list: "/missingpiece/requests/mine", titleKeys: T, metaKeys: ["status", "skills"],
        actions: [{ label: "Close", path: "/missingpiece/requests/{id}/close", body: {}, showIf: { key: "status", values: ["open"] } }],
        create: { label: "Post a missing piece", path: "/missingpiece/requests", fields: [
          { name: "title", label: "What is blocking you?", required: true },
          { name: "description", label: "Details", type: "textarea" },
          { name: "skills", label: "Skills needed (comma separated)", type: "list" },
          { name: "field", label: "Field" },
          { name: "visibility", label: "Visibility", type: "select", options: ["targeted", "board"] },
        ] },
      },
      {
        title: "Inbox", list: "/missingpiece/inbox", titleKeys: T, metaKeys: ["skills", "status"],
        actions: [
          { label: "I can help", path: "/missingpiece/requests/{id}/respond", body: { response: "help" }, showIf: { key: "my_status", values: ["pinged"] } },
          { label: "Decline", path: "/missingpiece/requests/{id}/respond", body: { response: "decline" }, showIf: { key: "my_status", values: ["pinged"] } },
        ],
      },
      { title: "Open board", list: "/missingpiece/board", titleKeys: T, metaKeys: ["skills", "field"] },
    ],
  },
  {
    slug: "opportunities", label: "Opportunities", group: "Discover", module: "missingpiece",
    description: "Grants, calls and prizes matched to teams.",
    sections: [
      {
        title: "Opportunities", list: "/missingpiece/opportunities", titleKeys: T, metaKeys: ["kind", "deadline", "fields"],
        create: { label: "Share an opportunity", path: "/missingpiece/opportunities", fields: [
          { name: "kind", label: "Kind", type: "select", options: ["grant", "conference", "postdoc", "job"], required: true },
          { name: "title", label: "Title", required: true },
          { name: "description", label: "Description", type: "textarea" },
          { name: "fields", label: "Fields (comma separated)", type: "list" },
          { name: "deadline", label: "Deadline", type: "date" },
          { name: "url", label: "Link", example: "https://example.org/call", hint: "https://…" },
        ] },
      },
      {
        title: "Team invites", list: "/missingpiece/team-invites", titleKeys: ["opportunity_title"], metaKeys: ["inviter_name", "status"], itemKey: "invite_id",
        actions: [
          { label: "Accept", path: "/missingpiece/team-invites/{id}/answer", body: { accept: true } },
          { label: "Decline", path: "/missingpiece/team-invites/{id}/answer", body: { accept: false } },
        ],
      },
    ],
  },
  {
    slug: "replicate", label: "Replicate This", group: "Research tools", module: "missingpiece",
    description: "Challenge a result to be replicated; independent teams post outcomes.",
    sections: [{
      title: "Replication challenges", list: "/missingpiece/replications", titleKeys: T, metaKeys: ["status", "subject_kind", "required_agreeing"],
      create: { label: "New challenge", path: "/missingpiece/replications", fields: [
        { name: "subject_kind", label: "Subject", type: "select", options: ["paper", "post", "registry"], required: true },
        { name: "subject_id", label: "Identifier (DOI, post or registry record id)", required: true },
        { name: "title", label: "Title", required: true },
        { name: "description", label: "What should be replicated", type: "textarea" },
        { name: "code_url", label: "Code URL", example: "https://example.org/code" },
        { name: "data_url", label: "Data URL", example: "https://example.org/data" },
      ] },
    }],
  },
  {
    slug: "ledger", label: "Contribution ledger", group: "Groups", module: "ledger", needsGroup: true,
    description: "Who did what in a group, reviewed by peers, with CRediT role export and collaboration agreements.",
    notices: ["Collaboration agreements are templates, not legal advice."],
    sections: [
      {
        title: "Contributions", list: "/ledger/groups/{group_id}/contributions", titleKeys: ["description", "kind"], metaKeys: ["kind", "status", "credit_roles", "date"],
        actions: [
          { label: "Confirm", path: "/ledger/contributions/{id}/review", body: { verdict: "confirm" }, showIf: LIVE_ENTRY },
          { label: "Dispute", path: "/ledger/contributions/{id}/review", body: { verdict: "dispute" }, prompt: { key: "note", label: "Why?" }, showIf: LIVE_ENTRY },
        ],
        create: { label: "Log a contribution", path: "/ledger/contributions", fields: [
          { name: "group_id", label: "Group", fixed: "{group_id}" },
          { name: "subject_id", label: "Project or paper", required: true },
          { name: "kind", label: "Kind", type: "select", options: ["code", "data", "writing", "analysis", "review", "idea", "other"], required: true },
          { name: "description", label: "Description", type: "textarea" },
          { name: "credit_roles", label: "CRediT roles", type: "multi", example: ["Software", "Formal analysis"],
            options: ["Conceptualization", "Data curation", "Formal analysis", "Funding acquisition", "Investigation", "Methodology",
              "Project administration", "Resources", "Software", "Supervision", "Validation", "Visualization",
              "Writing - original draft", "Writing - review & editing"],
            hint: "Leave all unticked to use the usual roles for the kind you picked." },
          { name: "links", label: "Links (comma separated)", type: "list", example: ["https://example.org/commit/1"] },
        ] },
      },
      { title: "CRediT summary (export)", list: "/ledger/groups/{group_id}/summary", single: true },
      {
        title: "Collaboration agreements", list: "/ledger/groups/{group_id}/agreements", titleKeys: T, metaKeys: ["status", "current_version"],
        actions: [
          { label: "Propose", path: "/ledger/agreements/{id}/propose", body: {}, showIf: { key: "status", values: ["draft"] } },
          { label: "Sign", path: "/ledger/agreements/{id}/sign", body: {}, showIf: { key: "status", values: ["proposed"] } },
        ],
        create: { label: "Draft from template", path: "/ledger/agreements", fields: [
          { name: "group_id", label: "Group", fixed: "{group_id}" },
          { name: "title", label: "Title" },
        ] },
      },
    ],
  },
  {
    slug: "governance", label: "Governance", group: "Groups", module: "governance", needsGroup: true,
    description: "Group charters, proposals and votes, and disputes with volunteer mediators.",
    notices: ["Mediation is community-run and is not legal advice or arbitration."],
    sections: [
      {
        title: "Charter", list: "/governance/groups/{group_id}/charter", single: true,
        create: { label: "Adopt a charter", path: "/governance/groups/{group_id}/charter", fields: [
          { name: "template", label: "Template", type: "select", options: ["standard", "small_team", "open_community"] },
        ] },
      },
      {
        title: "Proposals", list: "/governance/groups/{group_id}/proposals", titleKeys: T, metaKeys: ["status", "action", "closes_at"],
        actions: [
          { label: "Vote yes", path: "/governance/proposals/{id}/vote", body: { choice: "yes" }, showIf: OPEN },
          { label: "Vote no", path: "/governance/proposals/{id}/vote", body: { choice: "no" }, showIf: OPEN },
          { label: "Abstain", path: "/governance/proposals/{id}/vote", body: { choice: "abstain" }, showIf: OPEN },
        ],
        create: { label: "New proposal", path: "/governance/groups/{group_id}/proposals", fields: [
          { name: "title", label: "Title", required: true },
          { name: "action", label: "Action", type: "select", options: ["custom", "change_charter", "admit_member"], required: true,
            hint: "custom: a decision with no automatic effect; change_charter: payload {\"template\": \"small_team\"}; admit_member: payload {\"user_id\": \"…\"}" },
          { name: "payload", label: "Details (JSON)", type: "json", initial: "{}" },
        ] },
      },
      {
        title: "My disputes", list: "/governance/disputes", titleKeys: ["statement", "subject_kind"], metaKeys: ["status", "subject_kind"],
        actions: [
          { label: "Accept resolution", path: "/governance/disputes/{id}/respond", body: { accept: true }, showIf: { key: "status", values: ["mediation"] } },
          { label: "Reject resolution", path: "/governance/disputes/{id}/respond", body: { accept: false }, showIf: { key: "status", values: ["mediation"] } },
          { label: "Add mediation note", path: "/governance/disputes/{id}/notes", prompt: { key: "note", label: "Mediation note (only you, the mediator, see these)" }, showIf: { key: "you_mediate", values: [true] } },
        ],
        create: { label: "Open a dispute", path: "/governance/disputes", fields: [
          { name: "group_id", label: "Group", fixed: "{group_id}" },
          { name: "subject_kind", label: "About", type: "select", options: ["contribution", "authorship", "agreement", "conduct", "other"], required: true },
          { name: "subject_id", label: "Reference (id or link)", required: true },
          { name: "parties", label: "Other parties (user ids, comma separated)", type: "list", required: true, example: ["$user"], hint: "Members of this group" },
          { name: "statement", label: "What happened", type: "textarea", required: true },
        ] },
      },
    ],
  },
  {
    slug: "dead-ends", label: "Dead ends", group: "Research tools", module: "feed",
    description: "Record approaches that did not work so others do not repeat them.",
    sections: [{
      title: "My dead ends", list: "/feed/dead-ends", titleKeys: ["title"], metaKeys: ["visibility", "methods"],
      actions: [{ label: "Delete", method: "DELETE", path: "/feed/dead-ends/{id}", danger: true }],
      create: { label: "Record a dead end", path: "/feed/dead-ends", fields: [
        { name: "title", label: "What did not work", required: true },
        { name: "body", label: "Details", type: "textarea" },
        { name: "methods", label: "Methods (comma separated)", type: "list" },
        { name: "visibility", label: "Visibility", type: "select", options: ["private", "public"] },
      ] },
    }],
  },
  {
    slug: "paper-rooms", secondOpinion: "paper_room", label: "Paper Rooms", group: "Research tools", module: "paperrooms",
    description: "A room per paper: AI summary (labelled), discussion, and journal clubs that schedule themselves.",
    notices: ["Summaries are AI-generated and labelled as such; check them against the paper."],
    sections: [
      {
        title: "Paper rooms", list: "/paperrooms", titleKeys: ["title", "doi", "arxiv_id"], metaKeys: ["year", "doi"],
        // The list holds only rooms you are in, so it offers Leave; rooms are joined from a connection's invitation.
        actions: [{ label: "Leave", path: "/paperrooms/{id}/leave", body: {} }],
        create: { label: "Open a room", path: "/paperrooms", fields: [
          { name: "identifier", label: "DOI or arXiv id", required: true, example: "10.1234/agora.contract", hint: "e.g. 10.1038/s41586-020-2649-2 or 2301.01234" },
          { name: "audience", label: "Audience", type: "select", options: ["mine", "network"] },
        ] },
      },
      {
        title: "Start a journal club", create: { label: "Create journal club", path: "/paperrooms/clubs", fields: [
          { name: "group_id", label: "Group", type: "group", required: true },
          { name: "name", label: "Name", required: true },
          { name: "cadence", label: "Cadence", type: "select", options: ["weekly", "biweekly", "monthly"] },
        ] },
      },
    ],
  },
  {
    slug: "agents", secondOpinion: "agent", label: "AI agents", group: "AI", module: "agents",
    description: "Your personal agent and the approvals queue. Agents are always labelled and never act without your approval.",
    notices: ["Everything here is AI-generated and labelled. Nothing is sent until you approve it."],
    sections: [
      { title: "Personal agent", list: "/agents/personal", single: true, create: { label: "Set up my agent", path: "/agents/personal", fields: [{ name: "name", label: "Agent name" }] } },
      {
        title: "Approvals queue", list: "/agents/approvals", titleKeys: ["action"], metaKeys: ["status", "created_at"],
        actions: [
          { label: "Approve", path: "/agents/approvals/{id}/approve", body: {} },
          { label: "Reject", path: "/agents/approvals/{id}/reject", body: {}, danger: true },
        ],
      },
      {
        title: "Ask for a draft", create: { label: "Draft with my agent", path: "/agents/personal/drafts", fields: [
          { name: "kind", label: "Kind", type: "select", options: ["post", "intro_note"], required: true },
          { name: "instructions", label: "Instructions", type: "textarea" },
        ] },
      },
      { title: "Usage", list: "/agents/usage", single: true },
    ],
  },
  {
    slug: "group-assistant", secondOpinion: "group", label: "Group AI assistant", group: "AI", module: "agents", needsGroup: true,
    description: "Ask the group's AI assistant. Answers are labelled AI; posting to the group needs approval.",
    notices: ["AI answers are labelled and may be wrong."],
    sections: [
      { title: "Enable for this group", create: { label: "Enable assistant", path: "/agents/groups/{group_id}/assistant", fields: [{ name: "enabled", label: "Enabled", type: "checkbox" }] } },
      { title: "Ask", create: { label: "Ask the assistant", path: "/agents/groups/{group_id}/ask", fields: [{ name: "text", label: "Question", type: "textarea", required: true }] } },
    ],
  },
  {
    slug: "bots", label: "Bots", group: "Groups", module: "bots", needsGroup: true,
    description: "Install bots in a group. Bots are labelled and limited to the commands they declare.",
    sections: [
      { title: "Installed in this group", list: "/bots/groups/{group_id}", titleKeys: ["name", "handle"], metaKeys: ["kind", "status", "commands"], actions: [{ label: "Remove", method: "DELETE", path: "/bots/groups/{group_id}/{id}", danger: true }] },
      { title: "Directory", list: "/bots/directory", titleKeys: ["name", "handle"], metaKeys: ["kind", "commands"], actions: [{ label: "Install in group", path: "/bots/groups/{group_id}", body: { bot_id: "{id}" } }] },
    ],
  },
  {
    slug: "payments", label: "Wallet and split plans", group: "Trust and deals", module: "payments", needsGroup: true,
    description: "Group wallet ledger and monthly split plans. Checkout happens on the web only.",
    notices: ["Sandbox payments: no real money moves. Agora never holds funds; the payment processor does."],
    sections: [
      { title: "My wallet", list: "/payments/me/wallet", single: true },
      { title: "Group wallet", list: "/payments/groups/{group_id}/wallet", single: true },
      {
        title: "Split plans", list: "/payments/groups/{group_id}/plans", titleKeys: ["name"], metaKeys: ["mode", "monthly_amount_minor", "active"],
        itemKey: "plan_id",
        actions: [{ label: "Delete", method: "DELETE", path: "/payments/plans/{id}", danger: true }],
        create: { label: "New split plan", path: "/payments/groups/{group_id}/plans", fields: [
          { name: "name", label: "Name" },
          { name: "mode", label: "Mode", type: "select", options: ["equal", "single"], required: true, hint: "equal: every member pays the same share; single: one member pays" },
          { name: "payer_user_id", label: "Payer (single mode only)", type: "person", includeMe: true, example: "$me" },
          { name: "monthly_amount_minor", label: "Monthly amount (cents)", type: "number", required: true },
          { name: "currency", label: "Currency", type: "select", options: ["USD", "CAD", "EUR"] },
        ] },
      },
      { title: "Contributions due", list: "/payments/groups/{group_id}/contributions", titleKeys: ["period", "user_id"], metaKeys: ["status", "amount_minor"], itemKey: "contribution_id", actions: [{ label: "Pay (sandbox checkout)", path: "/payments/contributions/{id}/checkout", body: { method: "card" }, openUrl: "url", showIf: { key: "status", values: ["open"] } }] },
    ],
  },
  {
    slug: "workspaces", label: "Workspaces", group: "Groups", module: "workspaces", needsGroup: true,
    description: "A private server the group rents (or already owns): create, lifecycle status, upload rules and keys.",
    notices: [
      "Sandbox provider in this environment: no real servers are created or billed.",
      "Keys: the group owns the server and the keys. Each admin registers an X25519 (age) public key; Agora stores public keys only and has no access to the server. Optionally the recovery secret is split k-of-n among members (Agora stores only the policy). Lose the keys and Agora cannot recover the data.",
      "Upload rules (none, malware_scan, strip_metadata, redact_personal_data) run on your server, not at Agora: Agora scans nothing. redact_personal_data is best-effort, not anonymisation. Changes go through a group vote; an admin then applies them on the server.",
    ],
    sections: [
      { title: "Catalog", list: "/workspaces/catalog", single: true },
      {
        title: "This group's workspaces", list: "/workspaces/groups/{group_id}", titleKeys: ["template", "id"], metaKeys: ["state", "region", "plan"],
        itemsKey: "workspace",
        actions: [{ label: "Resume", path: "/workspaces/{id}/resume", body: {}, showIf: { key: "state", values: ["paused"] } }, { label: "Export", path: "/workspaces/{id}/export", body: {} }, { label: "End", path: "/workspaces/{id}/end", body: {}, danger: true, showIf: { key: "end_requested", values: [false] } }],
        create: { label: "Create workspace", path: "/workspaces/groups/{group_id}", fields: [
          // Options come from GET /workspaces/catalog (the server's provider); the static lists are fallbacks.
          { name: "provider", label: "Server provider", type: "select", options: ["fake"], optionsFrom: { path: "/workspaces/catalog", key: "provider" }, required: true },
          { name: "region", label: "Region", type: "select", options: ["ams"], optionsFrom: { path: "/workspaces/catalog", key: "regions", value: "id", label: "city" }, required: true },
          { name: "plan", label: "Plan", type: "select", options: ["small-1c-2g"], optionsFrom: { path: "/workspaces/catalog", key: "plans", value: "id", label: "id" }, required: true },
          { name: "template", label: "Template", type: "select", required: true, optionsFrom: { path: "/workspaces/catalog", key: "templates", value: "id", label: "label" },
            options: ["notebooks", "files", "code", "mix", "lab-datascience", "lab-latex", "lab-git", "lab-bioinformatics", "lab-gpu-ml"] },
          { name: "upload_rules", label: "Upload rules (optional)", type: "multi", example: ["malware_scan"], options: ["malware_scan", "strip_metadata", "redact_personal_data"] },
          { name: "admin_keys", label: "Your admin public key (X25519)", type: "admin-key", required: true,
            hint: "Each admin's key; Agora stores public keys only. Generate one here and save the private key, or paste an age1… recipient." },
          { name: "installs", label: "Tool bundles (optional)", type: "installs",
            example: { fields: ["biology"], bundles: ["essentials", "biology"], tools: ["salmon"], with_optional: false, tiers: ["open"] },
            hint: "Installed by agora-install at first boot, after the workspace is up. Everything is logged on the server; nothing is reported to Agora." },
        ] },
      },
    ],
  },
  {
    slug: "escrow", label: "Escrow deals", group: "Trust and deals", module: "escrow", custom: true,
    description: "Deal Cards: parties, deliverable, check, price, milestones, licence, arbiter, state and actions.",
    notices: ["Sandbox payments. Agora never holds deal money: the card processor holds funds until acceptance. Not legal advice."],
    sections: [],
  },
  {
    slug: "assists", label: "Assists", group: "Discover", module: "assists",
    description: "Thank someone for help; accepted assists show on their profile.",
    sections: [
      {
        title: "Received", list: "/assists/received", titleKeys: ["text"], metaKeys: ["status", "giver_id", "visible"],
        actions: [{ label: "Accept", path: "/assists/{id}/respond", body: { accept: true, visible: true }, showIf: PENDING }, { label: "Decline", path: "/assists/{id}/respond", body: { accept: false }, showIf: PENDING }],
      },
      {
        title: "Given", list: "/assists/given", titleKeys: ["text"], metaKeys: ["status", "receiver_id"],
        create: { label: "Give an assist", path: "/assists", fields: [
          { name: "receiver_id", label: "Who helped you", type: "person", required: true, example: "$user" },
          { name: "text", label: "What they did and what it unblocked", type: "textarea", required: true, hint: "At least 40 characters",
            example: "Reviewed my power analysis and caught a wrong variance, which unblocked the grant resubmission." },
          { name: "link", label: "Link (URL or DOI)", example: "https://example.org/notes" },
        ] },
      },
    ],
  },
  {
    slug: "rosetta", label: "Blind Spot Report", group: "Discover", module: "rosetta",
    description: "Rosetta: work from neighbouring fields you may be missing.",
    notices: ["AI-assisted report, labelled; verify before citing."],
    sections: [{ title: "Your report", list: "/rosetta/report", single: true, create: { label: "Regenerate", path: "/rosetta/report/regenerate", fields: [] } }],
  },
  {
    slug: "neutral-ground", label: "Neutral Ground", group: "Trust and deals", module: "neutralground", flagged: true,
    description: "A sealed room where two groups compare data; only signed exports leave.",
    sections: [{
      title: "Sessions", list: "/neutralground/sessions", titleKeys: ["purpose", "id"], metaKeys: ["status", "expires_at"],
      actions: [{ label: "Accept", path: "/neutralground/sessions/{id}/accept", body: {}, showIf: { key: "status", values: ["proposed"] } }, { label: "Cancel", path: "/neutralground/sessions/{id}/cancel", body: {}, showIf: { key: "status", values: ["proposed"] } }, { label: "Wipe", path: "/neutralground/sessions/{id}/wipe", body: {}, danger: true, showIf: { key: "status", values: ["open"] } }],
      itemKey: "session_id",
      create: { label: "Open a session", path: "/neutralground/sessions", fields: [
        { name: "group_a_id", label: "Your group", type: "group", required: true },
        { name: "group_b_id", label: "Other group id", required: true, example: "$othergroup", hint: "A group you are not in" },
        { name: "purpose", label: "Purpose", type: "textarea" },
        { name: "ttl_days", label: "Days (max 30)", type: "number" },
      ] },
    }],
  },
  {
    slug: "signed-skills", label: "Signed Skills", group: "AI", module: "signedskills", flagged: true, needsGroup: true,
    description: "Agent skills signed by their author, tested, endorsed and revocable.",
    notices: ["Skills are run by AI agents, which are always labelled and need your approval to act."],
    sections: [
      { title: "Skills", list: "/signedskills/skills", titleKeys: ["name"], metaKeys: ["status", "author_id"] },
      { title: "My skills", list: "/signedskills/skills/mine", titleKeys: ["name"], metaKeys: ["status"] },
      { title: "Installed in this group", list: "/signedskills/installs?target_kind=group&target_id={group_id}", titleKeys: ["name", "skill_id"], metaKeys: ["version", "sha256"], itemKey: "install_id", actions: [{ label: "Uninstall", method: "DELETE", path: "/signedskills/installs/{id}", danger: true }] },
    ],
  },
  {
    slug: "has-anyone-tried", label: "Has Anyone Tried This", group: "Research tools", module: "tally", flagged: true,
    description: "Ask a quiet question to people likely to know; get a tally of who tried it and what happened.",
    sections: [{
      title: "My questions", list: "/tally/questions", titleKeys: ["text"], metaKeys: ["status", "released"],
      create: { label: "Ask", path: "/tally/questions", fields: [
        { name: "text", label: "Has anyone tried...", type: "textarea", required: true, hint: "At least 10 characters" },
        { name: "tags", label: "Tags (comma separated)", type: "list" },
      ] },
    }],
  },
];

export const FEATURES: Feature[] = [...WAVE1_FEATURES, ...WAVE2_FEATURES];

/** A list path that needs no placeholder, to probe whether a flagged feature is enabled (404 "feature not enabled"). */
export function probePath(f: Feature): string | undefined {
  return f.sections.map((s) => s.list).find((l): l is string => !!l && !l.includes("{"));
}

export function featureBySlug(slug: string): Feature | undefined {
  return FEATURES.find((f) => f.slug === slug);
}

/** Locked features whose backend module has no router yet: listed on /tools as "planned", never linked. */
export const PLANNED: { label: string; group: NavGroup; module: string }[] = [];
