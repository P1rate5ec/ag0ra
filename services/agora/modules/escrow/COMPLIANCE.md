# Escrow compliance notes (Canada first)

Agora's company is registered in **Canada**. This file is a set of design rules and open questions for engineers.
It is **not legal advice**. A Canadian payments lawyer must confirm everything below before any real money moves.
All rails in this module default to fakes; the real adapters have only been run against local stand-ins
(Bitcoin Core regtest, stripe-mock, BTCPay on regtest). No real provider is called anywhere.

## The design rule

**Deal money never lands in a bank account, processor balance or wallet that Agora owns or controls.**

Source: Bank of Canada, *Supervisory policy for online marketplaces*, published 19 December 2025
(https://www.bankofcanada.ca/2025/12/supervisory-policy-for-online-marketplaces/). Checked by an agent on
2026-12-05. The policy says a marketplace is doing retail payment activities under the Retail Payment Activities Act
(RPAA) if it "receives funds in a bank account it owns or controls" in the payment flow between buyers and third-party
sellers. This is so "even if a marketplace contracts with another PSP", for example a PSP that pays sellers out.
It notes marketplaces may handle fund flows "to simplify conflict resolution between users", and says that does not
make the payment functions incidental. In short, running disputes does not get a platform out of scope.

What this means in the code:
- **Cards: "payment on acceptance", not escrow.** The charge goes to the **seller's own connected account**. Use a
  destination charge or direct charge with manual payouts, so the money sits in the seller's balance. Agora only
  controls *when* it pays out. Do **not** use the platform-balance mode. `StripeConnectEscrow` was switched
  (phase 1C) from "separate charges and transfers" to **direct charges on the seller's connected account with
  manual payouts** (`stripe_connect.py`); shapes proven on stripe-mock only. Agora's fee is invoiced separately.
- **Crypto: non-custodial.** In a 2-of-3 multisig the keys belong to buyer, seller and the **named arbiter**.
  Agora holds no key (`key_mode = "arbiter"`, the default). The old mode that used an Agora KMS key
  (`legacy_agora_key`) is **off** and kept for wave-1 tests only. The second option, an audited USDC contract
  (`stablecoin.py`), is an interface only. Agora writes and deploys no contract code.
- **Group wallets** (the `payments` module) hold members' money between payments. They are on the same lawyer list.

## Stripe

- Stripe's restricted-businesses list puts **"Escrow services"** under regulated financial products and services,
  where you must contact Stripe first (https://stripe.com/us/restricted-businesses/). **Verified** 2026-12-05.
- locked-ideas.md quotes Stripe as saying it "doesn't provide escrow services or support escrow accounts". **Not
  re-verified**: the exact quote did not turn up in this session's search, so a human should confirm it on Stripe's
  Connect docs. Either way the user-facing name is "payment on acceptance", and **Stripe's written approval of the
  exact flow comes first**.
- Hold periods: locked-ideas.md gives up to 90 days in most countries and 2 years in the US. Not re-verified.

## FINTRAC / PCMLTFA

- FINTRAC notice of 21 July 2022, "Crowdfunding platforms and certain payment service providers must register with
  FINTRAC" (https://fintrac-canafe.canada.ca/notices-avis/2022-07-21-eng). The page exists. Its full text was **not
  re-read** in this session. locked-ideas.md summarises it as: a business that intermediates payment between a
  buyer and a seller is a money services business (MSB) and must register.
- Hooks in the code: `compliance.sanctions_clear` (placeholder), `kyc_required` (the partner does KYC), per-deal and
  per-user caps. Wallet-address screening for crypto is **not implemented**.

## What the payments lawyer must confirm

1. Does controlling payout timing on the seller's own connected account (payment on acceptance) make Agora a PSP
   under the RPAA or an MSB under FINTRAC rules?
2. Does coordinating a 2-of-3 Bitcoin multisig in which Agora holds **no key** count as dealing in virtual currency
   or as custody? Same question for the USDC contract option. **Crypto needs the closest review.**
3. Does naming and paying an arbiter, whose rulings decide where funds go, change either answer?
4. Is the wording that makes arbiter decisions binding enforceable? Is the one-appeal panel (not built yet) needed?
5. Group wallets for workspace rent: are they safeguarded funds?
6. Sanctions: what screening of users and wallet addresses is required, and which regions must be blocked?
7. Consumer law: should early deals be limited to professionals and organisations?
8. Which audited USDC escrow contract and chain to use, and a review of its audit. This is a human/legal decision.
9. Licensed escrow partner (for example Escrow.com) for large or long deals: fees and Canadian coverage are unchecked.

## Not checked by an agent here

US FinCEN rulings (2014, 2019) and EU MiCA / ESMA Q&A 2933, as summarised in locked-ideas.md. Treat them as
unverified.
