"use client";
/** Role- and rail-specific steps of a deal: the named arbiter's answer, crypto keys and payout addresses, the card
 * seller's payout account, funding (card checkout / Bitcoin deposit address) and co-signing a crypto spend (PSBT
 * download, sign in your own wallet, upload). Agora never holds a key or the money. */
import { useState, type FormEvent } from "react";
import { escrow, SATS_PER_BTC, type Deal, type FundOut, type Milestone } from "@/lib/api/escrow";

type Act = (fn: () => Promise<unknown>) => Promise<void>;
type Role = "buyer" | "seller" | "arbiter" | string | undefined;
const PRE_FUNDING = ["draft", "proposed", "accepted"];

export function btc(sats: number): string {
  return `${(sats / SATS_PER_BTC).toFixed(8)} BTC`;
}

/** The named arbiter accepts (crypto: with the public key that becomes the third multisig key) or declines. */
export function ArbiterAnswer({ deal, act }: { deal: Deal; act: Act }) {
  const [pubkey, setPubkey] = useState("");
  if (deal.your_role !== "arbiter" || deal.arbiter?.status !== "nominated" || !PRE_FUNDING.includes(deal.state)) return null;
  const crypto = deal.rail === "crypto";
  return (
    <section className="card stack" aria-label="Arbiter role">
      <h3>You were named arbiter</h3>
      <p className="small muted">If a dispute comes up you decide one of three outcomes: pay the seller, refund the buyer, or split. Money can only go to them.</p>
      {crypto && (
        <div className="field"><label htmlFor="arb-pub">Your public key (compressed, hex, from your own wallet)</label>
          <input id="arb-pub" type="text" value={pubkey} onChange={(e) => setPubkey(e.target.value.trim())} /></div>
      )}
      <div className="row">
        <button className="btn btn-primary btn-sm" disabled={crypto && !pubkey} onClick={() => act(() => escrow.arbiterRespond(deal.id, true, crypto ? pubkey : undefined))}>Accept the arbiter role</button>
        <button className="btn btn-sm" onClick={() => act(() => escrow.arbiterRespond(deal.id, false))}>Decline</button>
      </div>
    </section>
  );
}

/** Crypto, buyer or seller, before funding: register your own public key and the address your share is paid to. */
export function KeyForm({ deal, act }: { deal: Deal; act: Act }) {
  const role = deal.your_role as Role;
  const [pubkey, setPubkey] = useState("");
  const [address, setAddress] = useState("");
  if (deal.rail !== "crypto" || (role !== "buyer" && role !== "seller") || !PRE_FUNDING.includes(deal.state)) return null;
  const mine = deal.pubkeys?.[role];
  function submit(e: FormEvent) {
    e.preventDefault();
    void act(() => escrow.setPubkey(deal.id, pubkey, address || undefined));
  }
  return (
    <form className="card stack" aria-label="Your wallet key" onSubmit={submit}>
      <h3>Your wallet key</h3>
      <p className="small muted">The deal money sits in a 2-of-3 address of your key, the other side&apos;s and the arbiter&apos;s. Agora never sees a private key. Network: {deal.network ?? "regtest"}.</p>
      {mine && <p role="status" className="small">Registered: <code>{mine.slice(0, 12)}…</code></p>}
      <div className="field"><label htmlFor="k-pub">Public key (compressed, hex)</label>
        <input id="k-pub" type="text" required value={pubkey} onChange={(e) => setPubkey(e.target.value.trim())} /></div>
      <div className="field"><label htmlFor="k-addr">{role === "buyer" ? "Refund address" : "Payout address"}</label>
        <input id="k-addr" type="text" value={address} onChange={(e) => setAddress(e.target.value.trim())} /></div>
      <div className="row"><button className="btn btn-sm" type="submit">{mine ? "Replace key" : "Register key"}</button></div>
    </form>
  );
}

/** Card seller, before funding: open (or reuse) the payout account at the payment partner. */
export function SellerPayouts({ deal, act }: { deal: Deal; act: Act }) {
  const [link, setLink] = useState<string | null>(null);
  if (deal.rail !== "card" || deal.your_role !== "seller" || !PRE_FUNDING.includes(deal.state)) return null;
  async function onboard() {
    const here = typeof window === "undefined" ? "" : window.location.href;
    await act(async () => {
      const out = await escrow.sellerAccount(deal.id, { country: "CA", return_url: here, refresh_url: here });
      setLink(out.onboarding_url ?? null);
    });
  }
  return (
    <section className="card stack" aria-label="Your payouts">
      <h3>Your payouts</h3>
      <p className="small muted">The buyer pays into your own account at the payment partner; Agora only says when it is paid out to you.</p>
      <div className="row"><button className="btn btn-sm" onClick={() => void onboard()}>Set up payouts</button></div>
      {link && <p role="status" className="small">Account ready. <a href={link} target="_blank" rel="noopener noreferrer">Finish the partner&apos;s identity steps</a></p>}
    </section>
  );
}

/** Buyer funds an accepted deal: card checkout, or the Bitcoin deposit address (then "Check for the deposit"). */
export function Funding({ deal, act }: { deal: Deal; act: Act }) {
  const [out, setOut] = useState<FundOut | null>(null);
  const crypto = deal.rail === "crypto";
  const buyerWaits = deal.your_role === "buyer" && deal.state === "accepted";
  if (!buyerWaits && !(crypto && deal.address && deal.state === "accepted")) return null;
  const arbiterPending = deal.arbiter && deal.arbiter.status !== "accepted";
  const address = out?.address ?? deal.address;
  return (
    <section className="card stack" aria-label="Funding">
      <h3>Funding</h3>
      {arbiterPending && <p className="small muted">The named arbiter must accept the role before the deal can be funded.</p>}
      {buyerWaits && !out && (
        <div className="row"><button className="btn btn-primary btn-sm" disabled={!!arbiterPending}
          onClick={() => act(async () => setOut(await escrow.fund(deal.id)))}>{crypto ? "Show the deposit address" : "Pay by card"}</button></div>
      )}
      {out && !crypto && (out.checkout_url
        ? <p role="status"><a className="btn btn-primary btn-sm" href={out.checkout_url} target="_blank" rel="noopener noreferrer">Open the payment page</a></p>
        : <p role="status" className="small">Payment started with the card partner. The deal shows as funded as soon as the partner confirms the payment.</p>)}
      {crypto && address && (out || deal.your_role !== "buyer") && (
        <div className="stack" role="status">
          <p className="small">Send exactly <strong>{btc(deal.total_minor)}</strong> to this 2-of-3 address ({deal.network}):</p>
          <code style={{ wordBreak: "break-all" }} data-testid="deposit-address">{address}</code>
          {deal.descriptor && <details><summary className="small">Descriptor (to watch it in your own wallet)</summary><code style={{ wordBreak: "break-all" }}>{deal.descriptor}</code></details>}
          <div className="row"><button className="btn btn-sm" onClick={() => act(() => escrow.checkFunding(deal.id))}>Check for the deposit</button></div>
        </div>
      )}
      {crypto && !deal.address && buyerWaits && <p className="small muted">The address appears once buyer, seller and arbiter have registered their keys.</p>}
    </section>
  );
}

function download(name: string, base64: string) {
  const url = URL.createObjectURL(new Blob([base64], { type: "text/plain" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

/** A crypto milestone waiting for signatures: download the PSBT, sign it in your own wallet, upload it back. */
export function Cosign({ deal, m, act }: { deal: Deal; m: Milestone; act: Act }) {
  const [text, setText] = useState("");
  const [info, setInfo] = useState<{ needs: string[]; signed: string[] } | null>(null);
  if (deal.rail !== "crypto" || !m.payout?.psbt_id || m.payout.txid) return null;
  async function fetchPsbt() {
    await act(async () => {
      const s = await escrow.psbt(deal.id, m.id);
      setInfo({ needs: s.needs, signed: s.signed });
      download(`agora-${deal.id}-${m.id}.psbt.txt`, s.psbt);
    });
  }
  async function upload(file: File | undefined) {
    if (file) setText((await file.text()).trim());
  }
  return (
    <div className="stack" aria-label={`Sign milestone ${m.position + 1}`} style={{ marginTop: 8 }}>
      <p className="small muted">This {m.payout.outcome ?? "spend"} needs two signatures{info ? ` (${info.needs.join(" + ")}; signed so far: ${info.signed.join(", ") || "none"})` : ""}. Sign the PSBT in your own wallet (for example Bitcoin Core <code>walletprocesspsbt</code>), then upload it.</p>
      <div className="row">
        <button className="btn btn-sm" type="button" onClick={() => void fetchPsbt()}>Download PSBT</button>
        <label className="btn btn-sm">Upload signed PSBT<input type="file" className="sr-only" accept=".txt,.psbt,text/plain" onChange={(e) => void upload(e.target.files?.[0])} /></label>
      </div>
      <label htmlFor={`psbt-${m.id}`} className="sr-only">Signed PSBT (base64)</label>
      <textarea id={`psbt-${m.id}`} placeholder="…or paste the signed PSBT (base64)" value={text} onChange={(e) => setText(e.target.value.trim())} />
      <div className="row"><button className="btn btn-primary btn-sm" type="button" disabled={!text} onClick={() => act(() => escrow.cosign(deal.id, m.id, text))}>Send my signature</button></div>
    </div>
  );
}

/** Accepted arbiter on a disputed deal: the three possible outcomes. */
export function ArbiterDecision({ deal, act }: { deal: Deal; act: Act }) {
  const [bps, setBps] = useState(5000);
  if (deal.your_role !== "arbiter" || deal.state !== "disputed" || deal.arbiter?.status !== "accepted") return null;
  return (
    <section className="card stack" aria-label="Arbiter decision">
      <h3>Your decision</h3>
      <div className="row">
        <button className="btn btn-sm" onClick={() => act(() => escrow.arbiterDecide(deal.id, "pay_seller"))}>Pay the seller</button>
        <button className="btn btn-sm" onClick={() => act(() => escrow.arbiterDecide(deal.id, "refund_buyer"))}>Refund the buyer</button>
      </div>
      <div className="row">
        <label htmlFor="arb-split" className="small">Buyer share (%)</label>
        <input id="arb-split" type="number" min={0} max={100} value={bps / 100} onChange={(e) => setBps(Math.round(Number(e.target.value) * 100))} style={{ width: 90 }} />
        <button className="btn btn-sm" onClick={() => act(() => escrow.arbiterDecide(deal.id, "split", bps))}>Split</button>
      </div>
    </section>
  );
}
