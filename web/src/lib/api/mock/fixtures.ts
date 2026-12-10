/** Realistic fixture data for mock mode. All people and papers are fictional. */
import type { AccountWire } from "../account";
import type { Profile } from "../profile";
import type { Work } from "../integrations";
import type { Suggestion, CollisionState } from "../matching";
import type { Report } from "../moderation";
import type { FeedStatus, FeedSuggestions } from "../feed";
import type { Notification, NotificationPrefs } from "../notifications";
import type { Group, GroupMember } from "../groups";
import type { Bot } from "../bots";
import type { AiSettings } from "../agents";
import { freshOnboarding } from "./onboarding";

interface RequestWire {
  id: string; from_user_id: string; to_user_id: string; note: string; proposed_time: string | null; status: string; created_at: string;
}

const ago = (h: number) => new Date(Date.UTC(2026, 11, 5, 10) - h * 3600_000).toISOString();

export function makeFixtures() {
  const me: AccountWire = {
    user_id: "u_ada", display_name: "Ada Okafor", email: "ada@example.org", orcid: "0000-0002-1825-0097", status: "active",
    adult_confirmed: true, age_checked: true, is_admin: false, is_agent: false, zulip_user_id: "12", mastodon_account_id: "m_u_ada",
    provisioning: { zulip: "done", mastodon: "done" },
  };
  const profiles: Record<string, Profile> = {
    u_ada: {
      user_id: "u_ada", display_name: "Ada Okafor",
      bio: "Computational ecologist modelling how plankton communities respond to warming oceans.",
      fields: ["Ecology", "Oceanography"], methods: ["Agent-based models", "Bayesian inference", "Python"],
      topics: ["Plankton dynamics", "Climate adaptation"], career_stage: "postdoc",
      goals: ["collaborator", "co-author"], languages: ["English", "Yoruba"], timezone: "Europe/Zurich",
      open_questions: ["Can diffusion models predict bloom timing better than ODEs?"],
      availability: "2-3 hours a week, Tue/Thu afternoons CET",
      links: { orcid: "https://orcid.org/0000-0002-1825-0097" },
      visibility: { bio: "public", fields: "public", open_questions: "matches", availability: "matches", languages: "followers" },
      mastodon_acct: "ada@social.agora.example",
    },
    u_lin: {
      user_id: "u_lin", display_name: "Lin Haoran",
      bio: "Applied mathematician working on stochastic PDEs and reaction-diffusion systems.",
      fields: ["Mathematics"], methods: ["Stochastic PDEs", "Julia", "Finite elements"],
      topics: ["Pattern formation", "Turing instabilities"], career_stage: "faculty", goals: ["collaborator", "mentor"],
      languages: ["English", "Mandarin"], timezone: "Asia/Singapore", open_questions: [], availability: null,
      links: {}, visibility: {},
    },
    u_sofia: {
      user_id: "u_sofia", display_name: "Sofía Ramírez",
      bio: "Single-cell biologist. Looking for help with Bayesian stats for sparse count data.",
      fields: ["Cell biology"], methods: ["scRNA-seq", "R", "Microscopy"], topics: ["Cell fate", "Developmental timing"],
      career_stage: "phd", goals: ["study group", "collaborator"], languages: ["Spanish", "English"],
      timezone: "America/Mexico_City", open_questions: ["How do you model zero-inflation properly?"],
      availability: "Evenings", links: {}, visibility: {},
    },
    u_kwame: {
      user_id: "u_kwame", display_name: "Kwame Mensah",
      bio: "Physicist turned climate data scientist.", fields: ["Physics", "Climate science"],
      methods: ["Python", "Machine learning"], topics: ["Extreme events"], career_stage: "industry",
      goals: ["co-author"], languages: ["English"], timezone: "Europe/London", open_questions: [], availability: null,
      links: {}, visibility: {},
    },
  };
  const works: Record<string, Work[]> = {
    u_ada: [
      { title: "Warming shifts phytoplankton bloom phenology in the North Atlantic", doi: "10.5555/agora.0001", year: 2025,
        abstract: "We combine agent-based simulation with satellite chlorophyll data...", topics: [{ name: "Phenology", field: "Ecology" }] },
      { title: "Bayesian calibration of individual-based plankton models", doi: "10.5555/agora.0002", year: 2023,
        topics: [{ name: "Model calibration", field: "Statistics" }] },
    ],
    u_lin: [{ title: "Noise-induced Turing patterns on growing domains", doi: "10.5555/agora.0101", year: 2024, topics: [{ name: "Pattern formation", field: "Mathematics" }] }],
  };
  const suggestions: Suggestion[] = [
    { user_id: "u_lin", display_name: "Lin Haoran", headline: "Applied mathematician, stochastic PDEs", fields: ["Mathematics"],
      score: 0.87, why: "You both use reaction-diffusion math: your bloom fronts are his travelling waves.", cross_field: true },
    { user_id: "u_sofia", display_name: "Sofía Ramírez", headline: "PhD, single-cell biology", fields: ["Cell biology"],
      score: 0.74, why: "She needs Bayesian inference for sparse counts; you calibrate models with it.", cross_field: true },
    { user_id: "u_kwame", display_name: "Kwame Mensah", headline: "Climate data scientist", fields: ["Physics", "Climate science"],
      score: 0.69, why: "Shared topic: climate extremes; overlapping co-author network.", cross_field: false },
  ];
  const ref = (id: string) => ({ user_id: id, display_name: profiles[id]?.display_name ?? id });
  const collision: CollisionState = { opted_in: true, collision: {
    user_id: "u_lin", display_name: "Lin Haoran", week: "2026-W49", score: 0.81,
    bridge: "You both use the same diffusion math: plankton bloom fronts and Turing patterns." } };
  const requests: RequestWire[] = [
    { id: "r1", from_user_id: "u_sofia", to_user_id: "u_ada", note: "Would love to chat about zero-inflated models!", proposed_time: null, status: "pending", created_at: ago(3) },
    { id: "r2", from_user_id: "u_ada", to_user_id: "u_kwame", note: "Saw your work on extremes, maybe a joint paper?", proposed_time: null, status: "pending", created_at: ago(30) },
  ];
  const connections: string[] = ["u_lin"];
  const reports: Report[] = [
    { id: "rep1", reporter_id: "u_sofia", kind: "feed_status", target_id: "s_991", target_user_id: "u_x", reason: "spam",
      details: "Repeated links to a paid journal.", status: "open", created_at: ago(5), source: "feed" },
  ];
  const status = (id: string, uid: string, text: string, h: number, r = 0, b = 0, f = 0): FeedStatus => ({
    id, account_id: `m_${uid}`, text, created_at: ago(h), replies: r, reblogs: b, favourites: f, url: null,
    author: ref(uid), discuss_group_id: null });
  const timeline: FeedStatus[] = [
    status("s1", "u_ada", "Preprint out! Bloom timing shifts by ~9 days per degree of warming. Feedback welcome.", 1, 4, 11, 37),
    status("s2", "u_lin", "Does anyone have a clean Julia implementation of an IMEX scheme for stiff reaction terms?", 4, 2, 0, 5),
  ];
  const forYou: FeedStatus[] = [
    { ...status("s3", "u_sofia", "Our lab is starting a reading group on hierarchical models for single-cell counts. Ecologists welcome!", 6, 1, 3, 9), score: 0.77, in_network: false,
      why: { lead: "match", source: "similar", reasons: [{ code: "match", share: 0.34 }, { code: "topic", share: 0.31 }, { code: "field", share: 0.1, fields: ["Statistics"] }],
        adjustments: [{ code: "out_of_network", factor: 0.75 }] } },
    { ...timeline[1]!, score: 0.71, in_network: true,
      why: { lead: "following", source: "following", reasons: [{ code: "asks", share: 0.3 }, { code: "follow", share: 0.27 }, { code: "fresh", share: 0.2 }], adjustments: [] } },
  ];
  const feedSuggestions: FeedSuggestions = {
    people: [{ ...ref("u_sofia"), why: "Needs your Bayesian skills", score: 0.74 }],
    groups: [{ group_id: "g_scm", name: "Single-cell modelling (discuss)" }],
  };
  const notifications: Notification[] = [
    { id: "n1", kind: "request.received", source: "agora", title: "New connect request", body: "Sofía Ramírez wants to connect.", data: { link: "/requests" }, read: false, created_at: ago(3) },
    { id: "n2", kind: "chat.mention", source: "chat", title: "Lin mentioned you", body: "in Bayesian Methods Reading Group > week 3", data: {}, read: false, created_at: ago(6) },
    { id: "n3", kind: "feed.favourite", source: "feed", title: "Kwame liked your post", body: "Preprint out! Bloom timing...", data: { link: "/home" }, read: true, created_at: ago(20) },
  ];
  const prefs: NotificationPrefs = {
    kinds: { "request.received": { push: true }, "matching.collision": { push: true, email_digest: true }, "feed.favourite": { push: false } },
    defaults: { in_app: true, push: true, email_digest: false }, quiet_start: null, quiet_end: null, timezone: "Europe/Zurich", push_include_body: false,
  };
  const groups: Group[] = [
    { id: "g_bayes", name: "Bayesian Methods Reading Group", description: "Weekly paper discussion on Bayesian methods across fields.",
      kind: "study", ai_policy: "post", status: "open", member_count: 4, max_members: 12, my_role: "admin", size_note: null, chat_channel_id: "31" },
    { id: "g_plankton", name: "Plankton Modelling", description: "Models, data and code for plankton ecology.",
      kind: "study", ai_policy: "humans_only", status: "open", member_count: 2, max_members: 12, my_role: "member", size_note: "Study groups work best with 3 to 12 people" },
  ];
  const members: Record<string, GroupMember[]> = {
    g_bayes: [{ ...ref("u_ada"), role: "admin" }, { ...ref("u_lin"), role: "member" }, { ...ref("u_sofia"), role: "member" },
      { user_id: "a_scribe", display_name: "Scribe (AI assistant)", is_agent: true, role: "member" }],
    g_plankton: [{ ...ref("u_ada"), role: "member" }, { ...ref("u_kwame"), role: "admin" }],
  };
  const bridgeBot: Bot = { id: "b_bridge", name: "Agora Bridge", handle: "bridge", description: "Opens chats and posts summaries to the feed.",
    kind: "builtin", label: "Agora built-in bot", commands: ["/summary"], is_public: true, status: "active" };
  const bots: Record<string, Bot[]> = {
    g_bayes: [bridgeBot,
      { id: "b_arxiv", name: "arXiv Watcher", handle: "arxiv", description: "Posts new stat.ME papers daily.", kind: "builtin", label: "Agora built-in bot", commands: ["/watch"], is_public: true, status: "active", config: { categories: ["stat.ME"] } },
      { id: "b_quiz", name: "Journal Quiz", handle: "quiz", description: "Third-party quiz bot.", kind: "webhook", label: "Third-party bot (not run by Agora)", commands: [], is_public: true, status: "active" },
    ],
    g_plankton: [bridgeBot],
  };
  const ai: AiSettings = { ai_opt_in: false, allow_prescreen: false, allow_rooms: false, shareable_fields: [], tiers: {} };
  return { me, profiles, works, suggestions, collision, requests, connections, reports, blocks: [] as string[],
    forYou, feedSuggestions, timeline, notifications, prefs, groups, members, bots, ai, onboarded: true,
    onboarding: freshOnboarding(false) };
}

export type Fixtures = ReturnType<typeof makeFixtures>;
