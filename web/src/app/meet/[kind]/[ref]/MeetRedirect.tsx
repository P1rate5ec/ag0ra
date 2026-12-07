"use client";
import { useEffect, useState } from "react";
import { ApiError } from "@/lib/api/http";
import { meet } from "@/lib/api/meet";
import { getSession } from "@/lib/auth/session";
import { saveReturnTo } from "@/lib/auth/returnTo";

/**
 * Token-free Agora call link (`/meet/<kind>/<ref>`, posted in chat or stored by modules). Asks the API for a fresh
 * signed Jitsi URL for the signed-in member and sends the browser there. The signed URL is never rendered, logged
 * or stored here: it only goes to `location.replace`.
 */
type State = "loading" | "unavailable" | "error";

/** Only http(s) targets (the API returns an absolute Jitsi URL; the mock a same-site path). */
export function safeTarget(url: string, origin: string): string | null {
  try {
    const u = new URL(url, origin);
    return u.protocol === "https:" || u.protocol === "http:" ? u.toString() : null;
  } catch {
    return null;
  }
}

export function MeetRedirect({ kind, callRef, go }: { kind: string; callRef: string; go: (url: string) => void }) {
  const [state, setState] = useState<State>("loading");
  useEffect(() => {
    let live = true;
    if (!getSession()) {
      saveReturnTo(`/meet/${encodeURIComponent(kind)}/${encodeURIComponent(callRef)}`);
      go("/signin");
      return;
    }
    meet.join(kind, callRef).then(
      (r) => {
        if (!live) return;
        const target = safeTarget(r.url, window.location.origin);
        if (target) go(target);
        else setState("error");
      },
      (e: unknown) => {
        if (!live) return;
        if (e instanceof ApiError && e.status === 401) {
          saveReturnTo(`/meet/${encodeURIComponent(kind)}/${encodeURIComponent(callRef)}`);
          go("/signin");
        } else setState(e instanceof ApiError && e.status === 404 ? "unavailable" : "error");
      },
    );
    return () => {
      live = false;
    };
  }, [kind, callRef, go]);
  if (state === "unavailable") return <p role="alert" className="centered">This call link is not available to you</p>;
  if (state === "error") return <p role="alert" className="centered">Could not open the call. Please try again.</p>;
  return <p className="centered muted">Opening the call…</p>;
}
