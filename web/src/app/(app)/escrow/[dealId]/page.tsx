"use client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { escrow } from "@/lib/api/escrow";
import { useApi } from "@/lib/useApi";
import { DealCard } from "@/components/escrow/DealCard";
import { PreviewTag } from "@/components/FeatureScreen";

export default function DealPage() {
  const { dealId } = useParams<{ dealId: string }>();
  const deal = useApi(() => escrow.get(dealId), [dealId]);
  return (
    <>
      <div className="spread" style={{ marginBottom: 16 }}><Link href="/escrow">← All deals</Link><PreviewTag /></div>
      {deal.error ? <p role="alert" className="alert alert-error">{deal.error}</p>
        : deal.loading || !deal.data ? <p className="muted">Loading…</p>
        : <DealCard deal={deal.data} onChange={deal.setData} />}
    </>
  );
}
