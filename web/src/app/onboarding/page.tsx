"use client";
import { useRouter } from "next/navigation";
import { Onboarding } from "@/components/Onboarding";
import { AgoraMark } from "@/components/AgoraMark";
import { MOTTO } from "@/components/ui";
import { LanguageSwitch } from "@/components/a11y/LanguageSwitch";
import { takeReturnTo } from "@/lib/auth/returnTo";

export default function OnboardingPage() {
  const router = useRouter();
  return (
    <main className="centered onboarding-page">
      <div className="onboarding-head">
        <span className="brand"><AgoraMark size={26} title="" className="mark" /><span className="word">Agora</span></span>
        <span className="row"><span className="motto-sm muted" lang="ja">{MOTTO}</span><LanguageSwitch /></span>
      </div>
      {/* Back to where the member was going before the one-time steps (an invite link), else Discover / Home. */}
      <Onboarding onDone={() => router.replace(takeReturnTo("/discover"))} onLater={() => router.replace(takeReturnTo("/home"))} />
    </main>
  );
}
