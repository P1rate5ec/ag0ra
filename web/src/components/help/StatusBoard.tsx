"use client";
import { useCallback, useEffect, useState } from "react";
import { checkHealth, type HealthReport, type PartState } from "@/lib/api/support";

const WORD: Record<PartState, string> = { up: "Working", down: "Having problems", unknown: "Not known" };
const COLOR: Record<PartState, string> = { up: "var(--green)", down: "var(--danger)", unknown: "var(--muted)" };

/** Up/down for each part of Agora, from the API's public health checks. Refreshes every minute. */
export function StatusBoard() {
  const [report, setReport] = useState<HealthReport | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    setBusy(true);
    try {
      setReport(await checkHealth());
    } finally {
      setBusy(false);
    }
  }, []);
  useEffect(() => {
    let alive = true;
    const tick = () => void checkHealth().then((r) => { if (alive) setReport(r); });
    tick();
    const t = setInterval(tick, 60_000);
    return () => { alive = false; clearInterval(t); };
  }, []);

  const down = report?.parts.some((p) => p.state === "down");
  return (
    <section className="stack" aria-label="Service status">
      {!report ? <p className="muted" aria-live="polite">Checking…</p> : (
        <>
          <p role="status" className={`alert${down ? " alert-warning" : ""}`}>
            {down ? "Some parts of Agora are having problems. We're on it." : "All checked parts of Agora are working."}
          </p>
          <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {report.parts.map((p) => (
              <li key={p.key} className="card spread" aria-label={`${p.label}: ${WORD[p.state]}`}>
                <span className="stack" style={{ gap: 4 }}>
                  <strong>{p.label}</strong>
                  {p.note && p.state === "down" && <span className="small muted">{p.note}</span>}
                </span>
                <span className="row small">
                  <span className="dot" aria-hidden="true" style={{ background: COLOR[p.state] }} />{WORD[p.state]}
                </span>
              </li>
            ))}
          </ul>
          <div className="row">
            <span className="small muted">Last checked <time dateTime={report.checkedAt}>{new Date(report.checkedAt).toLocaleTimeString()}</time></span>
            <button type="button" className="btn btn-sm" onClick={() => void load()} disabled={busy}>Check again</button>
          </div>
        </>
      )}
      <p className="small muted">Chat, the feed and video calls are not checked on this page yet.</p>
    </section>
  );
}
