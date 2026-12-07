"use client";
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { CARD_CURRENCIES, escrow, SATS_PER_BTC } from "@/lib/api/escrow";
import { useApi } from "@/lib/useApi";
import { PageHeader, EmptyState, StatusTag } from "@/components/ui";
import { Notices, PreviewTag } from "@/components/FeatureScreen";
import { money } from "@/components/escrow/DealCard";
import { featureBySlug } from "@/lib/features";

export default function EscrowPage() {
  const f = featureBySlug("escrow")!;
  const deals = useApi(() => escrow.list(), []);
  const [open, setOpen] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [rail, setRail] = useState<"card" | "crypto">("card");
  const unit = rail === "crypto" ? SATS_PER_BTC : 100;  // minor units: cents, or satoshis for BTC
  async function create(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const s = (k: string) => String(fd.get(k) ?? "").trim();
    try {
      await escrow.create({
        seller_id: s("seller_id"), title: s("title"), currency: rail === "crypto" ? "BTC" : s("currency"), rail,
        arbiter_id: s("arbiter_id") || undefined,
        card: { deliverable: s("deliverable"), check: { kind: s("check") }, licence: { terms: s("licence") } },
        milestones: s("milestones").split("\n").filter(Boolean).map((line) => {
          const [desc, amt] = line.split("|").map((x) => x.trim());
          return { description: desc ?? "", amount_minor: Math.round(Number(amt) * unit) };
        }),
      });
      setOpen(false);
      deals.reload();
    } catch (x) {
      setErr(x instanceof Error ? x.message : "Could not create deal");
    }
  }
  return (
    <>
      <PageHeader title="Escrow deals" subtitle={f.description} actions={<><PreviewTag /><button className="btn btn-primary" onClick={() => setOpen((o) => !o)}>{open ? "Cancel" : "New deal"}</button></>} />
      <Notices items={f.notices} />
      {open && (
        <form className="card stack" onSubmit={create} aria-label="New deal">
          {err && <p role="alert" className="alert alert-error">{err}</p>}
          <div className="field"><label htmlFor="d-title">Title</label><input id="d-title" name="title" type="text" required /></div>
          <div className="field"><label htmlFor="d-seller">Seller (user id)</label><input id="d-seller" name="seller_id" type="text" required /></div>
          <div className="field"><label htmlFor="d-deliv">Deliverable</label><textarea id="d-deliv" name="deliverable" required /></div>
          <div className="field"><label htmlFor="d-check">Check</label><select id="d-check" name="check"><option value="buyer_accepts">Buyer accepts</option><option value="tests_pass">Tests pass</option><option value="hash_matches">File hash matches</option></select></div>
          <div className="field"><label htmlFor="d-lic">Licence terms</label><input id="d-lic" name="licence" type="text" defaultValue="CC-BY-4.0" /></div>
          <div className="field"><label htmlFor="d-arb">Named arbiter (user id, no ties to either side)</label><input id="d-arb" name="arbiter_id" type="text" /></div>
          <div className="row">
            <div className="field"><label htmlFor="d-rail">Payment</label><select id="d-rail" name="rail" value={rail} onChange={(e) => setRail(e.target.value as "card" | "crypto")}><option value="card">Card (payment on acceptance)</option><option value="crypto">Bitcoin (2-of-3, non-custodial)</option></select></div>
            {rail === "card"
              ? <div className="field"><label htmlFor="d-cur">Currency</label><select id="d-cur" name="currency" defaultValue="USD">{CARD_CURRENCIES.map((c) => <option key={c}>{c}</option>)}</select></div>
              : <div className="field"><span className="small muted">Bitcoin deals are in BTC; each side and the arbiter register their own wallet key on the deal.</span></div>}
          </div>
          <div className="field"><label htmlFor="d-ms">Milestones (one per line: description | amount in {rail === "crypto" ? "BTC" : "the currency"})</label><textarea id="d-ms" name="milestones" required key={rail} defaultValue={rail === "crypto" ? "Draft | 0.001\nFinal | 0.002" : "Draft | 100\nFinal | 200"} /></div>
          <button className="btn btn-primary">Create draft deal</button>
        </form>
      )}
      <section className="card" aria-label="Deals">
        <h2>Your deals</h2>
        {deals.error ? <p role="alert" className="alert alert-error">{deals.error}</p>
          : deals.loading || !deals.data ? <p className="muted">Loading…</p>
          : deals.data.length === 0 ? <EmptyState />
          : (
            <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
              {deals.data.map((d) => (
                <li key={d.id} className="spread">
                  <Link href={`/escrow/${encodeURIComponent(d.id)}`}>{d.title}</Link>
                  <span className="row small">{d.your_role && <span className="tag">{d.your_role}</span>}<StatusTag status={d.state} />{money(d.total_minor, d.currency)}</span>
                </li>
              ))}
            </ul>
          )}
      </section>
    </>
  );
}
