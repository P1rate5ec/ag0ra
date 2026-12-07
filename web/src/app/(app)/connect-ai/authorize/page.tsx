"use client";
import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { byoagent } from "@/lib/api";
import { useApi } from "@/lib/useApi";
import { Async } from "@/components/ui";
import { Consent } from "@/components/ConnectAiConsent";

/** Consent screen: an AI app (Claude, ChatGPT, an IDE...) asks to use Agora for the signed-in member. */
export default function AuthorizePage() {
  return (
    <Suspense fallback={<p className="muted">Loading…</p>}>
      <Authorize />
    </Suspense>
  );
}

function Authorize() {
  const id = useSearchParams().get("request") ?? "";
  const req = useApi(() => (id ? byoagent.request(id) : Promise.reject(new Error("This link is missing its sign-in request. Start again from your AI app."))), [id]);
  return (
    <div className="card narrow stack" style={{ margin: "0 auto" }}>
      <Async state={req}>{(r) => <Consent req={r} />}</Async>
    </div>
  );
}
