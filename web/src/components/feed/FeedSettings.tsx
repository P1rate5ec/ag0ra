"use client";
// Settings > Home feed: which tab Home opens on, what For you may use, whether your posts may be suggested, and a
// plain account of how For you ranks. API: lib/api/feed.ts (services/agora/modules/feed/foryou).
import { useState } from "react";
import { feed } from "@/lib/api/feed";
import type { FeedPrefs, ForYouAbout } from "@/lib/api/feed";
import { clearSeen } from "@/lib/feed/seen";
import { useApi } from "@/lib/useApi";
import { Async } from "@/components/ui";
import { ConfirmButton } from "@/components/Confirm";
import { Glyph } from "@/components/Glyph";
import { useT } from "@/lib/i18n";

export function FeedSettingsSection() {
  const t = useT();
  const state = useApi(() => feed.preferences());
  return (
    <section id="feed" className="card stack" aria-labelledby="feed-h">
      <h2 id="feed-h" className="gh"><Glyph k="bond" />{t("settings.feed.title")}</h2>
      <Async state={state}>{(p) => <Controls initial={p} />}</Async>
    </section>
  );
}

type Toggle = "personalize" | "learn_from_activity" | "recommendable";

function Controls({ initial }: { initial: FeedPrefs }) {
  const t = useT();
  const [p, setP] = useState(initial);
  const [msg, setMsg] = useState<string | null>(null);
  const personal = p.ranker === "personal";
  const learned = p.signals.less + p.signals.more + p.signals.liked + p.signals.saved;

  async function save(changes: Parameters<typeof feed.setPreferences>[0]) {
    const before = p;
    setP({ ...p, ...changes });  // show the change at once; put it back if the server refuses
    setMsg(null);
    try {
      setP(await feed.setPreferences(changes));
      setMsg(t("settings.feed.saved"));
    } catch (e) {
      setP(before);
      setMsg(e instanceof Error ? e.message : t("fy.failed"));
    }
  }

  async function reset() {
    try {
      await feed.resetSignals();
      clearSeen();
      setP({ ...p, signals: { less: 0, more: 0, liked: 0, saved: 0 } });
      setMsg(t("settings.feed.resetDone"));
    } catch (e) {
      setMsg(e instanceof Error ? e.message : t("fy.failed"));
    }
  }

  const toggle = (key: Toggle, locked = false) => (
    <label className="check">
      <input type="checkbox" checked={p[key]} disabled={locked} onChange={(e) => save({ [key]: e.target.checked })} />
      <span><strong>{t(`settings.feed.${key}`)}</strong><br /><span className="small muted">{t(`settings.feed.${key}.help`)}</span></span>
    </label>
  );

  return (
    <>
      <fieldset className="stack" style={{ border: 0, padding: 0, margin: 0 }}>
        <legend className="lbl">{t("settings.feed.default")}</legend>
        {(["following", "for_you"] as const).map((v) => (
          <label key={v} className="check">
            <input type="radio" name="home-default" checked={p.home_default === v} onChange={() => save({ home_default: v })} />
            <span><strong>{t(`settings.feed.default.${v}`)}</strong><br /><span className="small muted">{t(`settings.feed.default.${v}.help`)}</span></span>
          </label>
        ))}
      </fieldset>
      {personal && toggle("personalize")}
      {personal && toggle("learn_from_activity")}
      {toggle("recommendable", p.recommendable_locked)}
      {p.recommendable_locked && <p className="small muted" style={{ margin: 0 }}>{t("settings.feed.recommendable.locked")}</p>}
      {personal && (
        <div className="spread">
          <span className="small">{t("settings.feed.learned", { n: learned })}</span>
          <ConfirmButton label={t("settings.feed.reset")} question={t("settings.feed.resetAsk")} yesLabel={t("settings.feed.reset")}
            onConfirm={reset} className="btn-sm" />
        </div>
      )}
      <p role="status" className="small muted" style={{ margin: 0 }}>{msg}</p>
      {personal && <HowItWorks />}
    </>
  );
}

function HowItWorks() {
  const t = useT();
  const [open, setOpen] = useState(false);
  const about = useApi(() => (open ? feed.forYouAbout() : Promise.resolve<ForYouAbout | null>(null)), [open]);
  return (
    <details className="fy-why" onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}>
      <summary><span>{t("fy.how")}</span></summary>
      <div className="fy-why-body stack">
        <p className="small">{t("settings.feed.how.intro")}</p>
        <Async state={about}>{(a) => (a ? (
          <>
            <table className="small">
              <caption className="sr-only">{t("settings.feed.how.signals")}</caption>
              <thead><tr><th scope="col">{t("settings.feed.how.signal")}</th><th scope="col">{t("settings.feed.how.weight")}</th></tr></thead>
              <tbody>
                {[...a.signals].sort((x, y) => y.weight - x.weight).map((s) => (
                  <tr key={s.code}><th scope="row" style={{ fontWeight: 400, textAlign: "left" }}>{t(`fy.signal.${s.code}`)}</th><td>{s.weight}</td></tr>
                ))}
              </tbody>
            </table>
            <p className="lbl" style={{ margin: 0 }}>{t("fy.adjustments")}</p>
            <ul className="small">{a.adjustments.map((x) => <li key={x.code}>{t(`fy.adj.${x.code}`)}</li>)}</ul>
            <p className="lbl" style={{ margin: 0 }}>{t("settings.feed.how.never")}</p>
            <ul className="small">{(["views", "private", "others", "outside"] as const).map((k) => <li key={k}>{t(`settings.feed.how.never.${k}`)}</li>)}</ul>
          </>
        ) : null)}</Async>
      </div>
    </details>
  );
}
