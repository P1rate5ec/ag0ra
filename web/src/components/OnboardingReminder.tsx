"use client";
import Link from "next/link";
import { useState } from "react";
import { useT } from "@/lib/i18n";

const KEY = "agora.onboardingReminder.dismissed";

/** After "I'll finish this later": a dismissible reminder on every app page (home is owned elsewhere, so it lives in
 * the shell). Dismissing hides it for this tab session only; the saved progress stays on the server. */
export function OnboardingReminder({ show }: { show: boolean }) {
  const t = useT();
  const [hidden, setHidden] = useState(() => typeof window !== "undefined" && window.sessionStorage.getItem(KEY) === "1");
  if (!show || hidden) return null;
  return (
    <aside className="alert spread onboarding-reminder" aria-label={t("ob.reminder.label")}>
      <span>{t("ob.reminder.text")}</span>
      <span className="row">
        <Link className="btn btn-sm btn-primary" href="/onboarding">{t("ob.reminder.continue")}</Link>
        <button type="button" className="btn btn-sm btn-ghost" onClick={() => { window.sessionStorage.setItem(KEY, "1"); setHidden(true); }}>
          {t("ob.reminder.dismiss")}
        </button>
      </span>
    </aside>
  );
}
