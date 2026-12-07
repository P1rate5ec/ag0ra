"use client";
import { LANGS, useLang } from "@/lib/i18n";

/** A one-click switch to the other language, for screens without Settings (sign-in, onboarding). The button names
 * the target language in that language, marked with its own lang. */
export function LanguageSwitch() {
  const [lang, setLang] = useLang();
  const other = LANGS.find((l) => l.id !== lang)!;
  return (
    <button type="button" className="btn btn-sm btn-ghost" lang={other.id} onClick={() => setLang(other.id)}>
      {other.label}
    </button>
  );
}
