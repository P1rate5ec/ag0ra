"use client";
import { useState } from "react";
import { agents, notifications, profile } from "@/lib/api";
import type { AiSettings } from "@/lib/api/agents";
import type { ChannelFlags, NotificationPrefs } from "@/lib/api/notifications";
import type { Profile, ProfileField } from "@/lib/api/profile";
import { useApi } from "@/lib/useApi";
import { Async, PageHeader } from "@/components/ui";
import { VisibilitySelect } from "@/components/VisibilitySelect";
import { FeedLinkCard } from "@/components/FeedLink";
import { FeedSettingsSection } from "@/components/feed/FeedSettings";
import { CodePrefsSection } from "@/components/CodePrefs";
import { Glyph } from "@/components/Glyph";
import { ReputationSettingsSection } from "@/components/Reputation";
import { AccessibilitySection } from "@/components/a11y/AccessibilitySection";
import { LanguageSection } from "@/components/a11y/LanguageSection";
import { SecuritySection } from "@/components/security/SecuritySection";
import { VaultRecoverySection } from "@/components/vault/KeyBackup";
import { SafetySection } from "@/components/safety/SafetySection";
import { NotificationExtrasSection } from "@/components/notifications/NotificationControls";
import { PrivacyCheckup } from "@/components/privacy/PrivacyCheckup";
import { DataControlsSection } from "@/components/privacy/DataControls";
import { SupportTicketsSection } from "@/components/help/SupportTicketsSection";
import { WhenEnabled } from "@/components/WhenEnabled";
import { useFeatures } from "@/lib/useFeatures";
import { isEnabled } from "@/lib/release";
import { useT, type MessageKey } from "@/lib/i18n";

const VIS_FIELDS: ProfileField[] = [
  "bio", "fields", "methods", "topics", "career_stage", "goals", "open_questions", "availability", "languages", "links",
];

/**
 * Settings. Each card is a self-contained section component with its own id (for #anchors); add new ones to the
 * stack below. Section text is translated with useT() (src/lib/i18n); cards from other folders may still be English.
 */
export default function SettingsPage() {
  const t = useT();
  const [result] = useState(() => {
    if (typeof window === "undefined") return null;
    const q = new URLSearchParams(window.location.search);
    const feed = q.get("feed");
    return feed ? { feed, reason: q.get("reason") ?? undefined } : null;
  });
  const p = useApi(() => profile.me());
  const prefs = useApi(() => notifications.prefs());
  const features = useFeatures();
  return (
    <>
      <PageHeader title={t("settings.title")} />
      <nav className="row settings-jump small" aria-label="Settings sections">
        {[["#security", "Security"], ["#safety", "Safety"], ["#feed", "Home feed"], ["#notification-extras", "Pause and quiet hours"],
          ["#accessibility", "Accessibility"], ["#data", "Your data"], ...(isEnabled(features.data, "vault") ? [["#vault-recovery", "Vault recovery"]] : [])].map(([href, label]) => <a key={href} href={href}>{label}</a>)}
      </nav>
      <div className="stack">
        <FeedLinkCard result={result} />
        <PrivacyCheckup />
        <SecuritySection />
        <WhenEnabled module="vault"><VaultRecoverySection /></WhenEnabled>
        <Async state={p}>{(prof) => <PrivacySection initial={prof} />}</Async>
        <SafetySection />
        <FeedSettingsSection />
        <WhenEnabled module="agents"><AiSettings /></WhenEnabled>
        <Async state={prefs}>{(s) => <NotifSection initial={s} enabled={(m) => isEnabled(features.data, m)} />}</Async>
        <NotificationExtrasSection />
        <LanguageSection />
        <AccessibilitySection />
        <WhenEnabled module="reputation"><ReputationSettingsSection /></WhenEnabled>
        <CodePrefsSection />
        <SupportTicketsSection />
        <DataControlsSection />
      </div>
    </>
  );
}

function Saved({ msg, error }: { msg: string | null; error?: string | null }) {
  return (
    <>
      {error && <p role="alert" className="alert alert-error small">{error}</p>}
      <p role="status" className="small muted" style={{ margin: 0 }}>{msg}</p>
    </>
  );
}

/** Saves a settings card: the confirmation, or what went wrong (a refusal or no connection), never silence. */
function useSave(): { msg: string | null; error: string | null; save: (fn: () => Promise<unknown>, done: string) => Promise<void> } {
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  async function save(fn: () => Promise<unknown>, done: string) {
    setMsg(null);
    setError(null);
    try {
      await fn();
      setMsg(done);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save. Try again.");
    }
  }
  return { msg, error, save };
}

function PrivacySection({ initial }: { initial: Profile }) {
  const t = useT();
  const [vis, setVis] = useState(initial.visibility);
  const { msg, error, save } = useSave();
  return (
    <form id="privacy" className="card stack" aria-labelledby="privacy-h" onSubmit={(e) => { e.preventDefault(); void save(() => profile.update({ visibility: vis }), t("settings.privacy.saved")); }}>
      <h2 id="privacy-h" className="gh"><Glyph k="key" />{t("settings.privacy.title")}</h2>
      <p className="small muted">{t("settings.privacy.intro")}</p>
      {VIS_FIELDS.map((f) => (
        <VisibilitySelect key={f} id={`set-vis-${f}`} label={t(`field.${f}` as MessageKey)} value={vis[f] ?? "public"} onChange={(v) => setVis({ ...vis, [f]: v })} />
      ))}
      <div className="row"><button className="btn btn-primary btn-sm" type="submit">{t("settings.privacy.save")}</button></div>
      <Saved msg={msg} error={error} />
    </form>
  );
}

/** Loads the AI settings only when the agents module is on (its routes answer 404 while it is off). */
function AiSettings() {
  const ai = useApi(() => agents.settings());
  return <Async state={ai}>{(s) => <AiSection initial={s} />}</Async>;
}

function AiSection({ initial }: { initial: AiSettings }) {
  const t = useT();
  const [s, setS] = useState(initial);
  const { msg, error, save } = useSave();
  return (
    <form id="ai" className="card stack" aria-labelledby="ai-h" onSubmit={(e) => { e.preventDefault(); void save(() => agents.update(s), t("settings.ai.saved")); }}>
      <h2 id="ai-h" className="gh"><Glyph k="know" />{t("settings.ai.title")}</h2>
      <p className="small muted">{t("settings.ai.intro")}</p>
      <label className="check"><input type="checkbox" checked={s.ai_opt_in} onChange={(e) => setS({ ...s, ai_opt_in: e.target.checked })} />
        <span>{t("settings.ai.optIn")}</span></label>
      <label className="check"><input type="checkbox" checked={s.allow_prescreen} onChange={(e) => setS({ ...s, allow_prescreen: e.target.checked })} />
        <span>{t("settings.ai.prescreen")}</span></label>
      <label className="check"><input type="checkbox" checked={s.allow_rooms} onChange={(e) => setS({ ...s, allow_rooms: e.target.checked })} />
        <span>{t("settings.ai.rooms")}</span></label>
      <div className="row"><button className="btn btn-primary btn-sm" type="submit">{t("settings.ai.save")}</button></div>
      <Saved msg={msg} error={error} />
    </form>
  );
}

/** Kinds most members get (notifications are sent with these kinds; others appear once saved). Labels: settings.notif.kind.<kind>. */
const COMMON_KINDS = [
  "connect_request", "request_accepted", "chat.message", "feed.mention", "feed.follow", "group_invite",
  "group_join_request", "escrow_funded", "escrow_delivered",
];
/** Kinds that belong to a feature module: listed only while that module is on for the member. */
const KIND_MODULE: Record<string, string> = { escrow_funded: "escrow", escrow_delivered: "escrow" };

function NotifSection({ initial, enabled }: { initial: NotificationPrefs; enabled: (module: string) => boolean }) {
  const t = useT();
  const [kinds, setKinds] = useState(initial.kinds);
  const [includeBody, setIncludeBody] = useState(initial.push_include_body);
  const { msg, error, save } = useSave();
  const flag = (k: string, ch: keyof ChannelFlags) => kinds[k]?.[ch] ?? initial.defaults[ch];
  const setFlag = (k: string, ch: keyof ChannelFlags, v: boolean) => setKinds({ ...kinds, [k]: { ...kinds[k], [ch]: v } });
  return (
    <form id="notifications" className="card stack" aria-labelledby="notif-h" onSubmit={(e) => {
      e.preventDefault();
      void save(() => notifications.setPrefs({ kinds, push_include_body: includeBody }), t("settings.notif.saved"));
    }}>
      <h2 id="notif-h" className="gh"><Glyph k="report" />{t("settings.notif.title")}</h2>
      <label className="check"><input type="checkbox" checked={includeBody} onChange={(e) => setIncludeBody(e.target.checked)} />
        <span>{t("settings.notif.body")}</span></label>
      <p className="small muted">{t("settings.notif.defaults")}</p>
      {[...COMMON_KINDS, ...Object.keys(kinds).filter((k) => !COMMON_KINDS.includes(k))]
        .filter((k) => !KIND_MODULE[k] || enabled(KIND_MODULE[k])).map((k) => (
        <fieldset key={k} className="row">
          <legend>{COMMON_KINDS.includes(k) ? t(`settings.notif.kind.${k}` as MessageKey) : k}</legend>
          {(["in_app", "push", "email_digest"] as const).map((ch) => (
            <label key={ch} className="check"><input type="checkbox" checked={flag(k, ch)} onChange={(e) => setFlag(k, ch, e.target.checked)} />
              <span>{t(`settings.notif.ch.${ch}`)}</span></label>
          ))}
        </fieldset>
      ))}
      <div className="row"><button className="btn btn-primary btn-sm" type="submit">{t("settings.notif.save")}</button></div>
      <Saved msg={msg} error={error} />
    </form>
  );
}
