"use client";
import { LegalFooter } from "@/components/help/LegalFooter";
import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { config } from "@/lib/config";
import { useAuth } from "@/lib/auth/AuthProvider";
import { buildAuthorizeUrl } from "@/lib/auth/oidc";
import { account } from "@/lib/api";
import { AgoraMark } from "@/components/AgoraMark";
import { MOTTO, MOTTO_EN } from "@/components/ui";
import { Glyph } from "@/components/Glyph";
import { GLYPHS } from "@/lib/glyphs";
import { takeReturnTo } from "@/lib/auth/returnTo";
import { useT } from "@/lib/i18n";
import { LanguageSwitch } from "@/components/a11y/LanguageSwitch";

export default function SignInPage() {
  return (
    <Suspense fallback={<Loading />}>
      <SignIn />
    </Suspense>
  );
}

function Loading() {
  const t = useT();
  return <p className="centered muted">{t("signin.loading")}</p>;
}

function SignIn() {
  const t = useT();
  const { session, signInDev } = useAuth();
  const params = useSearchParams();
  const router = useRouter();
  const [devUser, setDevUser] = useState("u_ada:moderator");
  const [birthDate, setBirthDate] = useState("");
  const [error, setError] = useState<string | null>(null);
  const ageStep = params.get("step") === "age" || !!session;
  // Signed in: the account says whether the one-time check is still needed. Until it answers, the form is not shown
  // (a returning member must not see, or start filling in, a check they already did).
  const [needsCheck, setNeedsCheck] = useState<boolean | null>(null);

  // Already signed in and confirmed: skip the age step.
  useEffect(() => {
    if (!session) return;
    account.me()
      .then((me) => {
        if (me.age_confirmed) router.replace(me.onboarded ? takeReturnTo("/home") : "/onboarding");
        else setNeedsCheck(true);
      })
      .catch(() => setNeedsCheck(true));
  }, [session, router]);

  async function oidc(idpHint?: string) {
    window.location.assign(await buildAuthorizeUrl({ idpHint }));
  }

  async function confirmAge(e: React.FormEvent) {
    e.preventDefault();
    if (!birthDate) return setError(t("signin.dobMissing"));
    try {
      const me = await account.confirmAge(birthDate);
      router.replace(me.onboarded ? takeReturnTo("/home") : "/onboarding");
    } catch (err) {
      setError(err instanceof Error ? err.message : t("signin.confirmFailed"));
    }
  }

  return (
    <div className="landing">
      <header className="landing-top">
        <span className="brand"><AgoraMark size={26} title="" className="mark" /><span className="word">Agora</span></span>
        <span className="row"><span className="lbl hide-sm">{t("signin.private")}</span><LanguageSwitch /></span>
      </header>
      <main className="landing-hero">
        <div className="wm" lang="ja" aria-hidden="true">{GLYPHS.star.kanji}</div>
        <div className="rule" aria-hidden="true">
          <span className="rule-label" data-n="01" data-label="Agora" />
          <span className="line" />
          <span className="rule-glyph"><Glyph k="star" size="lg" /></span>
        </div>
        <div className="landing-title">
          <AgoraMark size={104} title="" className="mark" />
          <h1 className="display"><span className="sr-only">{t("signin.welcome")}</span>Agora</h1>
        </div>
        <div className="motto">
          <p className="motto-jp" lang="ja">{MOTTO}</p>
          <p className="en">{MOTTO_EN}.</p>
        </div>
        <p className="lead">{t("signin.lead")}</p>
        <div className="landing-panel stack">
          {session && needsCheck !== true ? (
            <p className="muted" aria-live="polite">{t("signin.loading")}</p>
          ) : !ageStep ? (
            <>
              {config.devAuth ? (
                <form className="stack" onSubmit={(e) => { e.preventDefault(); signInDev(devUser); }}>
                  <div className="field">
                    <label htmlFor="dev-user">{t("signin.devUser")}</label>
                    <input id="dev-user" type="text" value={devUser} onChange={(e) => setDevUser(e.target.value)} required />
                    <span className="hint">Dev mode: sends <code>Bearer dev:&lt;user_id&gt;[:roles]</code>, e.g. <code>u_ada:moderator</code>. Never enable in production.</span>
                  </div>
                  <div className="row"><button className="btn btn-primary btn-lg" type="submit">{t("signin.devSubmit")}</button></div>
                </form>
              ) : (
                <div className="row">
                  <button className="btn btn-primary btn-lg" type="button" onClick={() => oidc()}>{t("signin.submit")}<span className="arrow" aria-hidden="true">→</span></button>
                  {config.orcidSignin && (
                    <button className="btn btn-lg" type="button" onClick={() => oidc("orcid")}>{t("signin.orcid")}</button>
                  )}
                </div>
              )}
            </>
          ) : (
            <form className="card stack" onSubmit={confirmAge}>
              <h2>{t("signin.checkTitle")}</h2>
              <div className="field">
                <label htmlFor="birth-date">{t("signin.dob")}</label>
                <input id="birth-date" type="date" value={birthDate} max={new Date().toISOString().slice(0, 10)}
                  onChange={(e) => setBirthDate(e.target.value)} required />
                <span className="hint">{t("signin.dobHint")}</span>
              </div>
              <div className="row"><button className="btn btn-primary" type="submit">{t("signin.continue")}</button></div>
            </form>
          )}
          {error && <p role="alert" className="alert alert-error">{error}</p>}
          <p className="small muted">{t("signin.promise")}</p>
        </div>
      </main>
      <section aria-label={t("signin.glance")} className="cells">
        <div><div className="v">{t("signin.cell.free")}</div><div className="lbl">{t("signin.cell.freeLbl")}</div></div>
        <div><div className="v">{t("signin.cell.optin")}</div><div className="lbl">{t("signin.cell.optinLbl")}</div></div>
        <div><div className="v">{t("signin.cell.perField")}</div><div className="lbl">{t("signin.cell.perFieldLbl")}</div></div>
        <div><div className="v">{t("signin.cell.private")}</div><div className="lbl">{t("signin.cell.privateLbl")}</div></div>
      </section>
      <footer className="landing-foot">
        <span className="row"><AgoraMark size={18} title="" className="mark" /><span className="motto-sm" lang="ja">{MOTTO}</span><span className="small en">{MOTTO_EN}</span></span>
        <span className="lbl">{t("signin.footer")}</span>
        <LegalFooter />
      </footer>
    </div>
  );
}
