"use client";
import { useState } from "react";
import { escrow, type Deal } from "@/lib/api/escrow";
import { ArbiterAnswer, ArbiterDecision, btc, Cosign, Funding, KeyForm, SellerPayouts } from "./EscrowPanels";
import { StatusTag } from "@/components/ui";
import { AskButton } from "@/components/Confirm";

export function money(minor: number, currency: string): string {
  if (currency === "BTC") return btc(minor);  // crypto deals are in satoshis
  return new Intl.NumberFormat("en-CA", { style: "currency", currency }).format(minor / 100);
}

/** The Deal Card: every term of a deal on one screen, with the actions your role can take in this state. */
export function DealCard({ deal, onChange }: { deal: Deal; onChange: (d: Deal) => void }) {
  const [err, setErr] = useState<string | null>(null);
  const role = deal.your_role;
  async function act(fn: () => Promise<unknown>) {
    setErr(null);
    try {
      await fn();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Action failed");
      return;
    }
    try {
      onChange(await escrow.get(deal.id));
    } catch (e) {  // e.g. a declined arbiter no longer sees the deal
      setErr(e instanceof Error ? e.message : "Action failed");
    }
  }
  const card = deal.card ?? {};
  const mySigned = role === "buyer" ? deal.buyer_signed : role === "seller" ? deal.seller_signed : true;
  const party = role === "buyer" || role === "seller";
  return (
    <article className="card stack" aria-label="Deal Card">
      <div className="spread">
        <div>
          <h2 style={{ marginBottom: 4 }}>{deal.title}</h2>
          <span className="small muted">You are the {role ?? "viewer"} · {deal.rail === "crypto" ? `Bitcoin 2-of-3 (${deal.network ?? "regtest"})` : "Card: payment on acceptance"}</span>
        </div>
        <span className="tag tag-accent" aria-label={`State ${deal.state}`}>{deal.state.replace(/_/g, " ")}</span>
      </div>
      {deal.notice && <p className="notice" role="note">{deal.notice}</p>}
      <dl className="stack" style={{ margin: 0, gap: 8 }}>
        <Row k="Parties">Buyer {deal.buyer_id ?? deal.buyer_group_id}{deal.buyer_signed ? " (signed)" : ""} · Seller {deal.seller_id}{deal.seller_signed ? " (signed)" : ""}</Row>
        <Row k="Deliverable">{card.deliverable || deal.description || "Not specified"}</Row>
        <Row k="Check">{card.check?.kind?.replace(/_/g, " ") ?? "buyer accepts"}{card.review_window_hours ? ` · ${card.review_window_hours} h review window` : ""}</Row>
        <Row k="Price">{money(deal.total_minor, deal.currency)}{deal.fee_bps !== undefined ? ` · platform fee ${(deal.fee_bps / 100).toFixed(1)}%` : ""}</Row>
        <Row k="Licence">{card.licence?.terms || "Not specified"}</Row>
        <Row k="Arbiter">{deal.arbiter ? `${deal.arbiter.user_id} (${deal.arbiter.status})` : "None named yet (required before funding)"}</Row>
      </dl>
      <section aria-label="Milestones">
        <h3>Milestones</h3>
        <ol className="stack" style={{ paddingLeft: 20, margin: 0 }}>
          {(deal.milestones ?? []).map((m) => (
            <li key={m.id}>
              <div className="spread">
                <span>{m.description || `Milestone ${m.position + 1}`} · {money(m.amount_minor, deal.currency)} <StatusTag status={m.state} /></span>
                <span className="row">
                  {role === "seller" && deal.state === "in_progress" && m.state === "pending" && (
                    <AskButton label="Mark delivered" prompt="Delivery note (optional)" submitLabel="Mark delivered" onSubmit={(note) => act(() => escrow.deliver(deal.id, m.id, note))} />
                  )}
                  {role === "buyer" && m.state === "delivered" && (
                    <button className="btn btn-sm btn-primary" onClick={() => act(() => escrow.approve(deal.id, m.id))}>Approve and release</button>
                  )}
                </span>
              </div>
              <Cosign deal={deal} m={m} act={act} />
            </li>
          ))}
        </ol>
      </section>
      <div className="row" aria-label="Actions">
        {deal.state === "draft" && party && <button className="btn" onClick={() => act(() => escrow.propose(deal.id))}>Propose</button>}
        {deal.state === "proposed" && party && !mySigned && <button className="btn btn-primary" onClick={() => act(() => escrow.sign(deal.id))}>Sign the Deal Card</button>}
        {deal.state === "funded" && role === "seller" && <button className="btn" onClick={() => act(() => escrow.start(deal.id))}>Start work</button>}
        {["draft", "proposed", "accepted"].includes(deal.state) && party && <button className="btn btn-danger" onClick={() => act(() => escrow.cancel(deal.id))}>Cancel</button>}
        {["funded", "in_progress"].includes(deal.state) && party && (
          <AskButton label="Open dispute" className="" danger required prompt="What went wrong?" submitLabel="Open dispute" onSubmit={(s) => act(() => escrow.dispute(deal.id, s))} />
        )}
      </div>
      {err && <p role="alert" className="alert alert-error">{err}</p>}
      <ArbiterAnswer deal={deal} act={act} />
      <KeyForm deal={deal} act={act} />
      <SellerPayouts deal={deal} act={act} />
      <Funding deal={deal} act={act} />
      <ArbiterDecision deal={deal} act={act} />
    </article>
  );
}

function Row({ k, children }: { k: string; children: React.ReactNode }) {
  return (
    <div className="row" style={{ alignItems: "baseline" }}>
      <dt className="small muted" style={{ minWidth: 110 }}>{k}</dt>
      <dd style={{ margin: 0 }}>{children}</dd>
    </div>
  );
}
