"use client";
import { useEffect, useState, useSyncExternalStore } from "react";
import { getServerSessionState, getSessionState, subscribeSession } from "@/lib/auth/session";
import { Landing } from "@/components/waitlist/Landing";

/**
 * `/`: the public landing page (what Agora is, and the waitlist) for signed-out visitors; signed-in members go to
 * /home. The feed-link callback also lands here with `?feed=linked` or `?feed=error&reason=...`: that result is shown
 * in Settings. Reads the session store directly (not useAuth), so it also works outside AuthProvider.
 */
export default function Index() {
  const { session, expired } = useSyncExternalStore(subscribeSession, getSessionState, getServerSessionState);
  const [phase, setPhase] = useState<"start" | "redirect" | "decide">("start");

  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    const feed = q.get("feed");
    if (feed === "linked" || feed === "error") {
      const next = new URLSearchParams({ feed });
      const reason = q.get("reason");
      if (feed === "error" && reason) next.set("reason", reason.slice(0, 40));
      window.location.replace(`/settings?${next}`);
      // eslint-disable-next-line react-hooks/set-state-in-effect -- one-time decision after mount
      setPhase("redirect");
      return;
    }
    // Decide on the next render: by then AuthProvider's own mount effect (which runs after this one) has restored
    // the stored session (or, in mock mode, signed in the fixture member).
    setPhase("decide");
  }, []);

  const signedIn = !!session && !expired;
  useEffect(() => {
    if (phase === "decide" && signedIn) window.location.replace("/home");
  }, [phase, signedIn]);

  if (phase !== "decide" || signedIn) return <p className="centered muted" role="status">Loading…</p>;
  return <Landing />;
}
