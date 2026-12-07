// Matches services/agora/modules/escrow/router.py (deals, Deal Card, named arbiter). Sandbox: no money moves.
import { http } from "./http";

export interface Milestone {
  id: string;
  position: number;
  amount_minor: number;
  description: string;
  condition: string;
  deadline: string | null;
  state: string;
  /** Pending crypto spend: `psbt_id` until it is broadcast (`txid`). Card: processor references. */
  payout?: { psbt_id?: string; txid?: string; outcome?: string; ref?: string; [k: string]: unknown };
}
export interface DealCard {
  deliverable?: string;
  check?: { kind: string; [k: string]: unknown };
  licence?: { terms: string; ipregistry_record_ids?: string[] };
  review_window_hours?: number;
  delivery_deadline?: string | null;
  grace_hours?: number;
  expertise?: string[];
}
export interface Deal {
  id: string;
  state: string;
  title: string;
  description?: string;
  purpose?: string;
  rail: string;
  currency: string;
  total_minor: number;
  fee_bps?: number;
  buyer_id: string | null;
  buyer_group_id?: string | null;
  seller_id: string;
  buyer_signed?: boolean;
  seller_signed?: boolean;
  dispute_id?: string | null;
  arbiter?: { user_id: string; status: string } | null;
  network?: string | null;
  address?: string | null;
  descriptor?: string | null;
  pubkeys?: { buyer: string | null; seller: string | null; arbiter: string | null; agora?: string | null };
  key_mode?: string | null;
  card?: DealCard | null;
  milestones?: Milestone[];
  your_role?: string;
  notice?: string;
}
export interface DealIn {
  seller_id: string;
  title: string;
  description?: string;
  currency?: string;
  rail?: "card" | "crypto";
  card?: DealCard;
  arbiter_id?: string;
  milestones: { amount_minor: number; description: string }[];
}
/** POST .../fund. Card: `checkout_url` (hosted page) and/or `client_secret` (processor's payment form). Crypto:
 * `address` to pay `amount_minor` satoshis to. */
export interface FundOut {
  deal_id: string;
  state: string;
  rail: string;
  amount_minor: number;
  currency: string;
  address?: string | null;
  checkout_url?: string | null;
  client_secret?: string | null;
  kyc_required?: boolean;
  notice?: string;
}
export interface SpendToSign {
  psbt_id: string;
  psbt: string;
  outcome: string;
  needs: string[];
  signed: string[];
  txid?: string | null;
  summary?: Record<string, unknown>;
}
/** Card currencies the API accepts (escrow/compliance.py); crypto deals are always BTC in satoshis. */
export const CARD_CURRENCIES = ["USD", "EUR", "GBP"] as const;
export const SATS_PER_BTC = 100_000_000;
const e = encodeURIComponent;
const d = (id: string) => `/escrow/deals/${e(id)}`;

export const escrow = {
  list: () => http.get<(Pick<Deal, "id" | "title" | "state" | "total_minor" | "currency" | "rail" | "buyer_id" | "seller_id"> & { your_role?: string })[]>("/escrow/deals"),
  get: (id: string) => http.get<Deal>(d(id)),
  create: (body: DealIn) => http.post<Deal>("/escrow/deals", body),
  audit: (id: string) => http.get<{ action: string; from: string; to: string; actor_id: string; at?: string }[]>(`${d(id)}/audit`),
  propose: (id: string) => http.post<Deal>(`${d(id)}/propose`),
  sign: (id: string) => http.post<Deal>(`${d(id)}/sign`),
  cancel: (id: string) => http.post<Deal>(`${d(id)}/cancel`),
  fund: (id: string) => http.post<FundOut>(`${d(id)}/fund`, {}),
  checkFunding: (id: string) => http.post<Deal>(`${d(id)}/check-funding`),
  setPubkey: (id: string, pubkey: string, payoutAddress?: string) =>
    http.post<Deal>(`${d(id)}/pubkey`, { pubkey, ...(payoutAddress ? { payout_address: payoutAddress } : {}) }),
  sellerAccount: (id: string, body: { country: string; return_url: string; refresh_url: string }) =>
    http.post<{ deal_id: string; account: string; onboarding_url?: string | null }>(`${d(id)}/seller-account`, body),
  start: (id: string) => http.post<Deal>(`${d(id)}/start`),
  deliver: (id: string, mid: string, note: string, fileHashes: string[] = []) => http.post<Deal>(`${d(id)}/milestones/${e(mid)}/deliver`, { note, file_hashes: fileHashes }),
  approve: (id: string, mid: string) => http.post<Deal>(`${d(id)}/milestones/${e(mid)}/approve`),
  releaseOnCheck: (id: string, mid: string) => http.post<Deal>(`${d(id)}/milestones/${e(mid)}/release-on-check`),
  psbt: (id: string, mid: string) => http.get<SpendToSign>(`${d(id)}/milestones/${e(mid)}/psbt`),
  cosign: (id: string, mid: string, psbt?: string) => http.post<Deal>(`${d(id)}/milestones/${e(mid)}/cosign`, psbt ? { psbt } : {}),
  dispute: (id: string, statement: string) => http.post<Record<string, unknown>>(`${d(id)}/dispute`, { statement }),
  arbiterRespond: (id: string, accept: boolean, pubkey?: string) =>
    http.post<Record<string, unknown>>(`${d(id)}/arbiter/respond`, { accept, ...(pubkey ? { pubkey } : {}) }),
  arbiterDecide: (id: string, outcome: "pay_seller" | "refund_buyer" | "split", buyerBps?: number) =>
    http.post<Record<string, unknown>>(`${d(id)}/arbiter/decide`, { outcome, ...(outcome === "split" ? { buyer_bps: buyerBps } : {}) }),
};
