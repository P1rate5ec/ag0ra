"use client";
import { useEffect } from "react";

/** The feed-link callback lands here with `?feed=linked` or `?feed=error&reason=...`: show the result in Settings. */
export default function Index() {
  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    const feed = q.get("feed");
    if (feed === "linked" || feed === "error") {
      const next = new URLSearchParams({ feed });
      const reason = q.get("reason");
      if (feed === "error" && reason) next.set("reason", reason.slice(0, 40));
      window.location.replace(`/settings?${next}`);
    } else window.location.replace("/home");
  }, []);
  return <p className="centered muted">Loading…</p>;
}
