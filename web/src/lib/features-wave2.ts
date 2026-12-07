/**
 * Wave-2 feature registry entries (routers that landed during wave 2). Same shape as FEATURES in features.ts,
 * matched to each module's router.py on 2026-12-05 ~11:45 UTC. Only list/create/item routes without extra path
 * params are wired generically; deeper flows (per-item pages) are listed as follow-ups in web/README.md.
 */
import type { Feature } from "./features";

const AI = "AI-assisted: output is labelled AI and may be wrong.";
const SANDBOX = "Sandbox payments: no real money moves. Agora never holds funds.";
const LEGAL = "Not legal advice.";

const COLD_READ_EXAMPLE = "We measured how quickly soil microbes recover after a drought in three grassland sites. "
  + "Recovery took weeks rather than days, and the slowest communities were the ones that had been most diverse before. "
  + "This suggests that diversity alone does not guarantee resilience in dry years.";
const MANY_HANDS_SCHEMA = JSON.stringify({ fields: { effect_size: { type: "number", required: true }, n: { type: "integer", required: true, min: 1 } } }, null, 1);
const PRO_AM_FORMAT = JSON.stringify({ fields: { region: { type: "string" }, observed_at: { type: "string" }, value: { type: "number" } } }, null, 1);
const TRAVEL_MANIFEST = JSON.stringify({ language: "python", entrypoint: "main.py", output_schema: { columns: [{ name: "group", type: "category" }, { name: "n", type: "count" }] } }, null, 1);
const SCORE_SHEET = JSON.stringify({ fields: [{ name: "accuracy", min: 0, max: 1, decimals: 3 }] }, null, 1);
const LTP_ASSERTIONS = JSON.stringify([{ kind: "row_count_at_least", params: { min: 1000 } }, { kind: "columns_include", params: { columns: ["id", "value"] } }], null, 1);

export const WAVE2_FEATURES: Feature[] = [
  {
    slug: "front-desk", secondOpinion: "front_desk", label: "Front Desk", group: "Publishing", module: "frontdesk",
    description: "A public desk for each of your papers: readers ask, the desk (AI, labelled) or you answer. Public pages live at /desk/<slug>.",
    notices: [AI],
    sections: [{
      title: "My desks", list: "/frontdesk/desks/mine", titleKeys: ["title", "slug"], metaKeys: ["slug", "status", "away"],
      create: { label: "Open a desk for a paper", path: "/frontdesk/desks", fields: [{ name: "identifier", label: "DOI, arXiv id or URL", required: true }] },
    }],
  },
  {
    slug: "second-opinion", label: "Second Opinion", group: "AI", module: "secondopinion",
    description: "Escalate a question to a vetted human expert. Use the “Get a second opinion” button on groups, paper rooms, desks and agents.",
    notices: ["Paid escalations are sandbox only and off until legal review.", SANDBOX],
    sections: [
      {
        title: "My escalations", list: "/secondopinion/escalations/mine", titleKeys: ["question"], metaKeys: ["state", "context_kind", "deadline_at"],
        create: { label: "Ask an expert", path: "/secondopinion/escalations", fields: [
          { name: "question", label: "Question", type: "textarea", required: true },
          { name: "context_kind", label: "Context", fixed: "other" },
          { name: "confidential", label: "Keep it confidential", type: "checkbox" },
        ] },
      },
      { title: "Expert inbox", list: "/secondopinion/inbox", titleKeys: ["question", "teaser"], metaKeys: ["your_status", "price_minor"] },
      { title: "My expert profile", list: "/secondopinion/expert", single: true },
    ],
  },
  {
    slug: "cold-read", label: "Cold Read", group: "Publishing", module: "coldread", custom: true,
    description: "A stranger from another field reads your abstract for 60 seconds and says what they took away.",
    sections: [
      {
        title: "Submit an abstract", create: { label: "Submit for a cold read", path: "/coldread/submissions", fields: [
          { name: "title", label: "Title", required: true },
          { name: "abstract", label: "Abstract", type: "textarea", required: true, hint: "200 to 4000 characters", example: COLD_READ_EXAMPLE },
          { name: "target", label: "Target reader", type: "select", options: ["anyone", "outside_field"], hint: "Anyone, or someone outside your field" },
          { name: "target_field", label: "Target field (optional)" },
        ] },
      },
      { title: "Volunteer", create: { label: "Save", path: "/coldread/volunteer", fields: [{ name: "active", label: "I volunteer to do cold reads", type: "checkbox" }] } },
    ],
  },
  {
    slug: "favor-loops", label: "Favor Loops", group: "Discover", module: "favorloops",
    description: "Offer and ask for small favours; loops of three or more are proposed for everyone to accept.",
    sections: [
      {
        title: "My offers and asks", list: "/favorloops/items/mine", titleKeys: ["title"], metaKeys: ["kind", "category", "status"],
        create: { label: "Add an offer or ask", path: "/favorloops/items", fields: [
          { name: "kind", label: "Kind", type: "select", options: ["offer", "need"], required: true },
          { name: "category", label: "Category", type: "select", options: ["skill", "instrument_time", "reagent", "code_review", "proofreading", "compute", "other"], required: true },
          { name: "title", label: "Title", required: true },
          { name: "description", label: "Description", type: "textarea" },
          { name: "hours", label: "Hours", type: "number" },
          { name: "remote_ok", label: "Remote is fine", type: "checkbox" },
        ] },
      },
      { title: "My loops", list: "/favorloops/loops/mine", titleKeys: ["summary"], metaKeys: ["status", "size"] },
    ],
  },
  {
    slug: "anomaly-drawer", label: "Anomaly Drawer", group: "Research tools", module: "anomaly",
    description: "File the weird results you could not explain; get matched with others who saw the same thing.",
    sections: [
      {
        title: "My anomalies", list: "/anomaly/entries", titleKeys: ["system", "observed"], metaKeys: ["method", "direction", "mode"],
        create: { label: "File an anomaly", path: "/anomaly/entries", fields: [
          { name: "system", label: "System", required: true },
          { name: "method", label: "Method", required: true },
          { name: "conditions", label: "Conditions", required: true },
          { name: "expected", label: "Expected", required: true },
          { name: "observed", label: "Observed", required: true, hint: "Fill at least 5 of the 7 descriptor fields, about 15 words in all." },
          { name: "magnitude", label: "Magnitude" },
          { name: "direction", label: "Direction" },
          { name: "tags", label: "Tags (comma separated)", type: "list" },
        ] },
      },
      { title: "Matches", component: "anomaly-matches" },
    ],
  },
  {
    slug: "grant-shelf", label: "Grant Shelf", group: "Research tools", module: "grantshelf", flagged: true,
    description: "Lend redacted past grant applications (funded or not) to people applying to the same scheme.",
    sections: [
      { title: "Search the shelf", list: "/grantshelf/search", titleKeys: ["funder", "scheme"], metaKeys: ["year", "field", "outcome"] },
      { title: "My applications", list: "/grantshelf/applications/mine", titleKeys: ["funder", "scheme"], metaKeys: ["year", "outcome"] },
      { title: "Loan requests to me", list: "/grantshelf/loans/incoming", titleKeys: ["part"], metaKeys: ["state"] },
    ],
  },
  {
    slug: "many-hands", label: "Many Hands", group: "Research tools", module: "manyhands",
    description: "Multi-lab studies: one protocol, many labs, shared authorship rules.",
    sections: [
      { title: "Open studies", list: "/manyhands/studies", titleKeys: T2(), metaKeys: ["status", "target_labs", "deadline"] },
      {
        title: "Mine", list: "/manyhands/mine", titleKeys: T2(), metaKeys: ["status"],
        create: { label: "Propose a study", path: "/manyhands/studies", fields: [
          { name: "title", label: "Title", required: true },
          { name: "summary", label: "Summary", type: "textarea", required: true },
          { name: "protocol", label: "Protocol", type: "textarea", required: true },
          { name: "required_methods", label: "Required methods (comma separated)", type: "list" },
          { name: "target_labs", label: "Target labs (2 to 200)", type: "number", initial: "20" },
          { name: "data_schema", label: "Data each lab returns (JSON)", type: "json", required: true, initial: MANY_HANDS_SCHEMA,
            hint: "fields: name -> {type: number|integer|string|boolean|enum, required, min, max, values}" },
        ] },
      },
    ],
  },
  {
    slug: "settle-it", label: "Settle It", group: "Trust and deals", module: "settleit",
    description: "Turn a disagreement into a test both sides agree on before seeing the result.",
    notices: ["Publishing results is off until legal review."],
    sections: [{
      title: "My disagreements", list: "/settleit/disputes", titleKeys: ["topic"], metaKeys: ["status"],
      create: { label: "Start one", path: "/settleit/disputes", fields: [
        { name: "other_user_id", label: "The other person", type: "person", required: true, example: "$user" },
        { name: "topic", label: "What you disagree about", type: "textarea", required: true },
        { name: "source_kind", label: "Where it started", type: "select", options: ["none", "feed_thread", "group"] },
        { name: "source_ref", label: "Feed thread or group id (if any)" },
      ] },
    }],
  },
  {
    slug: "pro-am", label: "Pro-Am Bridge", group: "Discover", module: "proam",
    description: "Skilled amateurs with equipment take on data requests from researchers.",
    sections: [
      { title: "Open requests", list: "/proam/requests", titleKeys: ["title"], metaKeys: ["kind", "region", "deadline"] },
      {
        title: "My requests", list: "/proam/requests/mine", titleKeys: ["title"], metaKeys: ["status"],
        create: { label: "Post a request", path: "/proam/requests", fields: [
          { name: "title", label: "Title", required: true },
          { name: "kind", label: "Kind", type: "select", options: ["observation", "build", "data_collection", "field_recording"], required: true },
          { name: "specs", label: "Specs", type: "textarea", required: true, hint: "At least 10 characters" },
          { name: "data_format", label: "Metadata to return (JSON)", type: "json", required: true, initial: PRO_AM_FORMAT },
          { name: "region", label: "Region (coarse, e.g. CA-ON)", example: "CA-ON" },
        ] },
      },
      { title: "My amateur profile", list: "/proam/profile", single: true },
    ],
  },
  {
    slug: "over-my-shoulder", label: "Over My Shoulder", group: "Research tools", module: "overmyshoulder",
    description: "Stuck at the bench? Ask an on-call helper to look over your shoulder on a video call.",
    sections: [
      {
        title: "My help requests", list: "/overmyshoulder/requests/mine", titleKeys: ["instrument", "problem"], metaKeys: ["state", "urgency"],
        actions: [
          { label: "Join video", method: "GET", path: "/overmyshoulder/requests/{id}/session", openUrl: "url", showIf: { key: "state", values: ["matched"] } },
          { label: "Mark complete", path: "/overmyshoulder/requests/{id}/complete", body: {}, showIf: { key: "state", values: ["matched"] } },
          { label: "Cancel", path: "/overmyshoulder/requests/{id}/cancel", body: {}, danger: true, showIf: { key: "state", values: ["dispatching", "matched", "unanswered"] } },
        ],
        create: { label: "Request help", path: "/overmyshoulder/requests", fields: [
          { name: "instrument", label: "Instrument", required: true },
          { name: "problem", label: "Problem", type: "textarea", required: true },
          { name: "urgency", label: "Urgency", type: "select", options: ["normal", "high", "low"] },
        ] },
      },
      { title: "Be a helper", create: { label: "Save helper profile", method: "PUT", path: "/overmyshoulder/helper", fields: [
        { name: "skills_text", label: "What you can help with", type: "textarea" },
        { name: "instruments", label: "Instruments (comma separated)", type: "list" },
        { name: "languages", label: "Languages (comma separated)", type: "list", initial: "en" },
      ] } },
      { title: "Go on call", create: { label: "I'm on call", path: "/overmyshoulder/helper/on-call", fields: [{ name: "minutes", label: "For how many minutes", type: "number", required: true }] } },
      {
        title: "Pings for me", list: "/overmyshoulder/pings", titleKeys: ["instrument", "problem"], metaKeys: ["urgency", "ping_status"],
        actions: [
          { label: "Accept", path: "/overmyshoulder/requests/{id}/accept", body: {}, showIf: { key: "ping_status", values: ["pinged"] } },
          { label: "Decline", path: "/overmyshoulder/requests/{id}/decline", body: {}, showIf: { key: "ping_status", values: ["pinged"] } },
          { label: "Join video", method: "GET", path: "/overmyshoulder/requests/{id}/session", openUrl: "url", showIf: { key: "ping_status", values: ["accepted"] } },
        ],
      },
    ],
  },
  {
    slug: "outside-ear", label: "Outside Ear", group: "Discover", module: "outsideear",
    description: "Talk a hard situation through with an experienced adviser outside your institution.",
    notices: ["Advisers are peers, not lawyers or counsellors. Not legal or medical advice; see the resources list for professional help."],
    sections: [
      { title: "Resources", list: "/outsideear/resources", titleKeys: ["name", "title"], metaKeys: ["region", "url"] },
      { title: "Your pen name", list: "/profile/persona", single: true,
        create: { label: "Set pen name", method: "PUT", path: "/profile/persona", fields: [
          { name: "pen_name", label: "Pen name (advisers see this, never your name)", required: true, example: "Quiet Heron" },
        ] } },
      {
        title: "My requests", list: "/outsideear/requests", titleKeys: ["situation"], metaKeys: ["status"],
        create: { label: "Ask for an outside ear", path: "/outsideear/requests", fields: [
          { name: "situation", label: "Situation (no names needed)", type: "textarea", required: true, hint: "20 to 4000 characters" },
          { name: "topics", label: "Topics", required: true },
        ] },
      },
      { title: "Offers", list: "/outsideear/offers", titleKeys: ["situation"], metaKeys: ["topics"] },
    ],
  },
  {
    slug: "references", label: "Two-Way References", group: "Trust and deals", module: "labrefs", flagged: true,
    description: "Ask former lab members about a lab, and labs about you; both directions, structured.",
    sections: [
      { title: "Labs", list: "/labrefs/labs", titleKeys: ["name"], metaKeys: ["institution_domain"] },
      { title: "My inquiries", list: "/labrefs/inquiries", titleKeys: ["lab_name"], metaKeys: ["status"] },
      { title: "Inbox", list: "/labrefs/inbox", titleKeys: ["title"], metaKeys: ["status"] },
    ],
  },
  {
    slug: "folklore", label: "Folklore File", group: "Research tools", module: "folklore", flagged: true,
    description: "The unwritten rules of a lab, field or instrument, confirmed by votes.",
    sections: [
      { title: "Entries", list: "/folklore/entries", titleKeys: ["text"], metaKeys: ["scope_kind", "scope_name", "confirmations"] },
      {
        title: "My statements", list: "/folklore/statements/mine", titleKeys: ["text"], metaKeys: ["status"],
        create: { label: "Add a statement", path: "/folklore/statements", fields: [
          { name: "scope_kind", label: "About a", type: "select", options: ["field", "method", "instrument", "process", "venue", "funder", "organisation"], required: true },
          { name: "scope_name", label: "Name", required: true },
          { name: "text", label: "Statement", type: "textarea", required: true },
        ] },
      },
    ],
  },
  {
    slug: "race-radar", label: "Race Radar", group: "Research tools", module: "raceradar", needsGroup: true,
    description: "Find out, privately, whether someone is working on the same thing (fingerprints, not text).",
    sections: [
      { title: "Alerts", list: "/raceradar/groups/{group_id}/alerts", titleKeys: ["label"], metaKeys: ["created_at"] },
      { title: "Fingerprints", list: "/raceradar/groups/{group_id}/fingerprints", titleKeys: ["label", "id"], metaKeys: ["blind", "created_at"] },
    ],
  },
  {
    slug: "unfinished-business", label: "Unfinished Business", group: "Research tools", module: "handover",
    description: "Hand over a stalled project to someone who will finish it, with credit agreed up front.",
    sections: [
      { title: "Exit interviews", list: "/handover/interviews", titleKeys: ["title"], metaKeys: ["status"] },
      { title: "Projects on offer", list: "/handover/offers", titleKeys: ["title"], metaKeys: ["skills", "credit_offered"] },
    ],
  },
  {
    slug: "who-has-this-data", label: "Who Has This Data", group: "Research tools", module: "datafinder",
    description: "Search dataset cards (not data) and ask the holder; identities are revealed only on agreement.",
    sections: [
      { title: "Search", create: { label: "Search", path: "/datafinder/search", fields: [
        { name: "text", label: "Describe the data you need", type: "textarea", required: true },
        { name: "modality", label: "Modality" },
        { name: "organism", label: "Organism" },
      ] } },
      { title: "My requests", list: "/datafinder/requests", titleKeys: ["summary", "message"], metaKeys: ["status"] },
    ],
  },
  {
    slug: "forgetful-referee", label: "Forgetful Referee", group: "Trust and deals", module: "referee",
    description: "A neutral AI referee checks a claim against a secret and forgets the secret afterwards.",
    notices: [AI],
    sections: [{ title: "Sessions", list: "/referee/sessions", titleKeys: ["purpose", "id"], metaKeys: ["status", "version"] }],
  },
  {
    slug: "traveling-analysis", label: "Traveling Analysis", group: "Research tools", module: "travelinganalysis",
    description: "Send your analysis to the data instead of the data to you; outputs are reviewed before release.",
    sections: [{
      title: "Packages", list: "/travelinganalysis/packages", titleKeys: ["title"], metaKeys: ["status", "owner_group_id"],
      create: { label: "Submit a package", path: "/travelinganalysis/packages", fields: [
        { name: "owner_group_id", label: "Data-holding group id (another group)", required: true, example: "$othergroup" },
        { name: "title", label: "Title", required: true },
        { name: "description", label: "Description", type: "textarea" },
        { name: "data_ref", label: "Data reference", required: true },
        { name: "code_sha256", label: "Analysis code archive", type: "file-sha256", required: true, hint: "Only its SHA-256 is sent; the archive stays with you until the data holder asks for it." },
        { name: "manifest", label: "Manifest (JSON)", type: "json", required: true, initial: TRAVEL_MANIFEST,
          hint: "language python|r|julia, entrypoint, output_schema.columns [{name, type: int|float|count|category|bool}]" },
      ] },
    }],
  },
  {
    slug: "house-exam", label: "House Exam", group: "AI", module: "houseexam",
    description: "A group's private exam for AI models: questions only you know the answers to.",
    notices: [AI],
    sections: [{ title: "Create an exam", create: { label: "Create exam", path: "/houseexam/exams", fields: [
      { name: "group_id", label: "Group", type: "group", required: true },
      { name: "title", label: "Title", required: true },
      { name: "approved_providers", label: "Approved model providers (comma separated)", type: "list" },
    ] } }],
  },
  {
    slug: "score", label: "Score", group: "AI", module: "score",
    description: "Score a model group's model on a data group's held-out data, without either side seeing the other's.",
    notices: [SANDBOX],
    sections: [{
      title: "Proposals", list: "/score/proposals", titleKeys: ["title"], metaKeys: ["status", "metrics"],
      create: { label: "Propose a scoring", path: "/score/proposals", fields: [
        { name: "model_group_id", label: "Model group (yours)", type: "group", required: true },
        { name: "data_group_id", label: "Data group id (the other party)", required: true, example: "$othergroup" },
        { name: "title", label: "Title", required: true },
        { name: "metrics", label: "Metrics (comma separated, 1 to 12)", type: "list", required: true, example: ["accuracy"] },
        { name: "sheet_schema", label: "Score sheet (JSON)", type: "json", required: true, initial: SCORE_SHEET,
          hint: "fields: [{name (lowercase), min, max, decimals}]" },
      ] },
    }],
  },
  {
    slug: "field-verdict", label: "Field Verdict", group: "AI", module: "fieldverdict",
    description: "Experts in a field vote blind on which AI model answers best.",
    notices: [AI],
    sections: [
      { title: "My standing", list: "/fieldverdict/me", single: true },
      { title: "My questions", list: "/fieldverdict/questions/mine", titleKeys: ["text"], metaKeys: ["field", "status"],
        create: { label: "Add a question", path: "/fieldverdict/questions", fields: [{ name: "field", label: "Field", required: true }, { name: "text", label: "Question", type: "textarea", required: true }] } },
    ],
  },
  {
    slug: "fine-tuning-labs", label: "Fine-tuning labs", group: "AI", module: "ftlabs",
    description: "Labs that fine-tune models for groups, with milestones and an acceptance exam.",
    notices: [SANDBOX],
    sections: [
      { title: "Labs", list: "/ftlabs/labs", titleKeys: ["name"], metaKeys: ["field", "capacity"] },
      { title: "My engagements", list: "/ftlabs/engagements", titleKeys: ["goal", "id"], metaKeys: ["status"] },
    ],
  },
  {
    slug: "agent-passport", label: "Agent Passport", group: "AI", module: "passport",
    description: "A signed passport for your agent and a spending allowance it cannot exceed.",
    notices: [SANDBOX, "Agents never act for you without approval beyond the allowance you set."],
    sections: [{ title: "Signing keys", list: "/passport/keys", single: true }],
  },
  {
    slug: "own-agent", label: "Bring your own agent", group: "AI", module: "byoagent",
    description: "Connect an outside agent (MCP) with scoped, expiring tokens; it is labelled AI everywhere.",
    sections: [
      { title: "My agents", list: "/byoagent/agents", titleKeys: ["name"], metaKeys: ["status"],
        create: { label: "Register an agent", path: "/byoagent/agents", fields: [{ name: "name", label: "Name", required: true }, { name: "description", label: "Description" }] } },
      { title: "Approvals", list: "/byoagent/approvals", titleKeys: ["action", "id"], metaKeys: ["status"] },
    ],
  },
  {
    slug: "pilot-match", label: "Pilot Match", group: "Research tools", module: "pilotmatch",
    description: "Tool builders find labs to pilot their tools, with data terms agreed first.",
    sections: [
      { title: "My pilots", list: "/pilotmatch/pilots/mine", titleKeys: ["title"], metaKeys: ["status", "field"],
        create: { label: "Post a pilot", path: "/pilotmatch/pilots", fields: [
          { name: "title", label: "Title", required: true },
          { name: "tool_description", label: "Tool", type: "textarea", required: true },
          { name: "field", label: "Field" },
          { name: "time_needed", label: "Time needed" },
        ] } },
      { title: "Inbox", list: "/pilotmatch/inbox", titleKeys: ["title"], metaKeys: ["status"] },
    ],
  },
  {
    slug: "co-op-model", label: "Co-op Model", group: "AI", module: "coopmodel", flagged: true,
    description: "Groups pool data to train a shared model under a rulebook.",
    sections: [{ title: "My co-ops", list: "/coopmodel/coops/mine", titleKeys: ["name"], metaKeys: ["status", "base_model"] }],
  },
  {
    slug: "near-miss", label: "Near-Miss Exchange", group: "AI", module: "nearmiss",
    description: "Share AI near-misses within trusted circles and turn them into tests.",
    needsGroup: true,
    sections: [
      { title: "My reports", list: "/nearmiss/reports/mine?group_id={group_id}", titleKeys: ["title"], metaKeys: ["severity", "status"] },
      { title: "Circles", list: "/nearmiss/circles?group_id={group_id}", titleKeys: ["name"], metaKeys: ["status"] },
    ],
  },
  {
    slug: "outside-testers", label: "Outside Testers", group: "AI", module: "outsidetesters", flagged: true,
    description: "Bounty programmes where outsiders test a group's model under agreed rules.",
    notices: [SANDBOX],
    sections: [{ title: "New programme", create: { label: "Create programme", path: "/outsidetesters/programmes", fields: [
      { name: "owner_group_id", label: "Your group", type: "group", required: true },
      { name: "title", label: "Title", required: true },
      { name: "model_label", label: "Model", required: true },
      { name: "domain", label: "Domain", type: "select", required: true, options: ["factual_correctness", "reasoning", "calculation", "citation_accuracy", "instruction_following", "bias_fairness", "privacy_leakage", "robustness"] },
      { name: "field", label: "Field", required: true },
      { name: "finding_definition", label: "What counts as a finding", type: "textarea", required: true },
      { name: "scope", label: "Scope", type: "textarea", required: true },
      { name: "rules", label: "Rules", type: "textarea", required: true },
      { name: "arbiter_id", label: "Named arbiter (not in your group)", type: "person", required: true, example: "$outsider" },
    ] } }],
  },
  {
    slug: "publishing", label: "Publishing", group: "Publishing", module: "publishing", flagged: true, needsGroup: true,
    description: "Manuscripts, preprints, open review and community journals.",
    sections: [
      { title: "This group's manuscripts", list: "/publishing/manuscripts?group_id={group_id}", titleKeys: ["title"], metaKeys: ["status", "license"] },
      { title: "Review invitations", list: "/publishing/invitations/mine", titleKeys: ["manuscript_title", "alias"], metaKeys: ["status"] },
    ],
  },
  {
    slug: "making-of", label: "The Making Of", group: "Publishing", module: "makingof", needsGroup: true,
    description: "The story behind a paper, from the group's own record, published only with everyone's opt-in.",
    sections: [{ title: "Stories", list: "/makingof/stories?group_id={group_id}", titleKeys: ["title", "id"], metaKeys: ["status", "group_id"] }, { title: "My opt-ins", list: "/makingof/optins", titleKeys: ["item_kind", "id"], metaKeys: ["item_id"] }],
  },
  {
    slug: "look-then-pay", label: "Look Then Pay", group: "Trust and deals", module: "lookthenpay", flagged: true,
    description: "Buyers verify claims about a dataset before paying; data released on acceptance.",
    notices: [SANDBOX, LEGAL],
    sections: [{ title: "List a dataset", create: { label: "Create listing", path: "/lookthenpay/listings", fields: [
      { name: "title", label: "Title", required: true },
      { name: "artifact_sha256", label: "The dataset file", type: "file-sha256", required: true, hint: "Only its SHA-256 is sent; the data stays with you until a buyer accepts." },
      { name: "assertions", label: "Claims a buyer can check (JSON)", type: "json", required: true, initial: LTP_ASSERTIONS,
        hint: "kinds: row_count_at_least, columns_include, sha256_equals, metric_at_least, format_is" },
      { name: "price_minor", label: "Price (cents)", type: "number", required: true },
      { name: "currency", label: "Currency", type: "select", options: ["USD", "CAD"] },
    ] } }],
  },
  {
    slug: "blind-validation", label: "Blind Validation", group: "Trust and deals", module: "blindvalidation", flagged: true,
    description: "Pay an independent lab to validate a result blind.",
    notices: [SANDBOX],
    sections: [{ title: "Commission a validation", create: { label: "Create study", path: "/blindvalidation/studies", fields: [{ name: "title", label: "Title", required: true }, { name: "field", label: "Field", required: true }, { name: "price_minor", label: "Price (cents)", type: "number", required: true }, { name: "currency", label: "Currency", type: "select", options: ["CAD", "USD"] }] } }],
  },
  {
    slug: "if-we-vanish", label: "If We Vanish", group: "Trust and deals", module: "ifwevanish", flagged: true,
    description: "An encrypted deposit released to named beneficiaries if your group stops checking in.",
    notices: [LEGAL],
    sections: [{ title: "New deposit", create: { label: "Create deposit", path: "/ifwevanish/deposits", fields: [
      { name: "title", label: "Title", required: true },
      { name: "artifact_sha256", label: "File to deposit", type: "file-sha256", required: true, encryptKeyField: "key_b64",
        hint: "Encrypted in your browser; you download the encrypted copy and store it. Agora keeps its hash and seals the key." },
      { name: "key_b64", label: "Key", type: "key-b64" },
      { name: "ciphertext_location", label: "Where you will store the encrypted copy (URL)", required: true, wrapKey: "uri", example: "https://example.org/deposit.enc" },
      { name: "heartbeat_days", label: "Check-in every (days)", type: "number", required: true, initial: "30" },
      { name: "k", label: "Release agents needed (k, at least 2)", type: "number", required: true, initial: "2", example: 2 },
      { name: "release_agents", label: "Release agents (user ids, comma separated, at least 2)", type: "list", required: true, example: ["$user", "$user2"] },
    ] } }],
  },
  {
    slug: "clean-title", label: "Clean Title", group: "Trust and deals", module: "cleantitle", flagged: true,
    description: "Check the rights chain of an item before you use or sell it.",
    notices: [LEGAL, "A check reports what Agora records show; it is not a title guarantee."],
    sections: [{ title: "Run a check", create: { label: "Check", path: "/cleantitle/check", fields: [{ name: "item_id", label: "Item (IP registry title id)", required: true }, { name: "purpose", label: "Purpose", type: "select", options: ["research", "commercial", "redistribution"], required: true }, { name: "derivative", label: "Derivative work", type: "checkbox" }] } }],
  },
  {
    slug: "human-hand", label: "Human Hand Record", group: "Trust and deals", module: "humanhand", flagged: true,
    description: "A record of which parts of a work were done by people and which by AI.",
    sections: [
      { title: "Categories", list: "/humanhand/categories", titleKeys: ["name", "key"], metaKeys: ["description"] },
      { title: "My records", list: "/humanhand/records", titleKeys: ["title"], metaKeys: ["status", "item_id"],
        create: { label: "New record", path: "/humanhand/records", fields: [{ name: "item_id", label: "Item id", required: true }, { name: "title", label: "Title", required: true }] } },
    ],
  },
  {
    slug: "rulebooks", label: "Rulebooks", group: "Groups", module: "rulebooks", flagged: true, needsGroup: true,
    description: "Pick a rulebook template for how your group shares data, credit and money.",
    sections: [
      { title: "Templates", list: "/rulebooks/templates", titleKeys: ["name", "key"], metaKeys: ["description"] },
      { title: "This group's rulebook", list: "/rulebooks/groups/{group_id}", single: true },
    ],
  },
  { slug: "tickles", label: "Tickles", group: "Groups", module: "tickles", custom: true, description: "Hypotheticals, world-building and \u201cis sci-fi becoming real?\u201d: your group votes proposals into a shared canon.", sections: [] },
  { slug: "idea-market", label: "Idea Market", group: "Trust and deals", module: "ideamarket", custom: true, flagged: true, description: "Post a sealed idea with a public teaser and match it with a builder.", notices: [LEGAL], sections: [] },
];

function T2(): string[] {
  return ["title", "name"];
}
