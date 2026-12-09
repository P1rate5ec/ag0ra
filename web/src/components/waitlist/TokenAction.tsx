"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { tokenFromLocation, waitlist } from "@/lib/api/waitlist";
import { useLang } from "@/lib/i18n";
import { waitlistProblem } from "./problems";
import { WORDS } from "./wording";

type Kind = "confirm" | "unsubscribe";
type State = { kind: "reading" } | { kind: "missing" } | { kind: "ready" } | { kind: "busy" } | { kind: "done" }
  | { kind: "error"; error: unknown };

/**
 * The page a waitlist e-mail link opens. The token sits in the URL fragment (#token=...), which browsers never send to
 * a server; it is read once, removed from the address bar, and posted only when the person presses the button (so a
 * mail scanner that opens links cannot confirm or unsubscribe on someone's behalf).
 */
export function TokenAction({ kind }: { kind: Kind }) {
  const [lang] = useLang();
  const w = WORDS[lang];
  const [state, setState] = useState<State>({ kind: "reading" });
  const token = useRef("");
  const resultRef = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    token.current = tokenFromLocation(window.location);
    if (window.location.hash || window.location.search) {
      window.history.replaceState(null, "", window.location.pathname);  // drop the token from the address bar
    }
    setState(token.current ? { kind: "ready" } : { kind: "missing" });
  }, []);
  useEffect(() => { if (state.kind === "done" || state.kind === "error") resultRef.current?.focus(); }, [state.kind]);

  async function act() {
    setState({ kind: "busy" });
    try {
      await (kind === "confirm" ? waitlist.confirm(token.current) : waitlist.unsubscribe(token.current));
      setState({ kind: "done" });
    } catch (e) {
      setState({ kind: "error", error: e });
    }
  }

  const title = kind === "confirm" ? w.confirmTitle : w.unsubTitle;
  const lead = kind === "confirm" ? w.confirmLead : w.unsubLead;
  const button = kind === "confirm" ? w.confirmButton : w.unsubButton;
  const busyLabel = kind === "confirm" ? w.confirming : w.unsubbing;
  const doneText = kind === "confirm" ? w.confirmed : w.unsubbed;
  return (
    <div className="stack">
      <h1>{title}</h1>
      {state.kind === "reading" && <p className="muted" role="status">{w.loading}</p>}
      {state.kind === "missing" && <p role="alert" className="alert alert-error">{w.noToken}</p>}
      {(state.kind === "ready" || state.kind === "busy" || state.kind === "error") && (
        <>
          <p className="lead">{lead}</p>
          {state.kind === "error" && (
            <p ref={resultRef} tabIndex={-1} role="alert" className="alert alert-error">{waitlistProblem(state.error, w, kind).message}</p>
          )}
          <div className="row waitlist-form">
            <button type="button" className={`btn btn-lg ${kind === "confirm" ? "btn-primary" : ""}`} onClick={() => void act()}
              disabled={state.kind === "busy"}>
              {state.kind === "busy" ? busyLabel : state.kind === "error" ? w.retry : button}
            </button>
          </div>
        </>
      )}
      <div role="status" aria-live="polite">
        {state.kind === "done" && <p ref={resultRef} tabIndex={-1} className="alert">{doneText}</p>}
      </div>
      <p className="small"><Link href="/">{w.home}</Link></p>
    </div>
  );
}
