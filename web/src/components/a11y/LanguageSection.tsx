"use client";
import { Glyph } from "@/components/Glyph";
import { LANGS, useLang, useT, type Lang } from "@/lib/i18n";

/** Settings card: interface language (English / Français), saved on this device. */
export function LanguageSection() {
  const t = useT();
  const [lang, setLang] = useLang();
  return (
    <section id="language" className="card stack" aria-labelledby="lang-h">
      <h2 id="lang-h" className="gh"><Glyph k="talk" />{t("settings.lang.title")}</h2>
      <div className="field">
        <label htmlFor="lang-select">{t("settings.lang.label")}</label>
        <select id="lang-select" value={lang} onChange={(e) => setLang(e.target.value as Lang)} aria-describedby="lang-hint">
          {/* Each language is named in itself, and marked so screen readers pronounce it right. */}
          {LANGS.map((l) => <option key={l.id} value={l.id} lang={l.id}>{l.label}</option>)}
        </select>
        <span id="lang-hint" className="hint">{t("settings.lang.hint")}</span>
      </div>
    </section>
  );
}
