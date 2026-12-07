"use client";
import { Async } from "@/components/ui";
import { business, priceLabel, type PlansInfo } from "@/lib/api/business";
import { useApi } from "@/lib/useApi";
import s from "./business.module.css";

export function PromiseList({ items }: { items: string[] }) {
  return (
    <ul className={s.promise} aria-label="Never for sale">
      {items.map((i) => <li key={i}>{i}</li>)}
    </ul>
  );
}

export function PlanCards({ info }: { info: PlansInfo }) {
  return (
    <div className={s.cards}>
      {info.plans.map((p) => (
        <article key={p.id} className={`${s.plan} ${p.id === "business" ? s.planFeatured : ""}`} aria-label={`${p.label} plan`}>
          <div className={s.cardHead}><span className={s.cardName}>{p.label}</span><span className={s.meta}>{p.kinds.join(" · ")}</span></div>
          <div className={s.price}>{priceLabel(p)}</div>
          <p className="small" style={{ margin: 0 }}>{p.summary}</p>
          <ul className={s.planList}>
            <li>{p.seats} seats</li>
            <li>{p.open_briefs} open brief{p.open_briefs === 1 ? "" : "s"}</li>
            <li>{p.contacts_per_month ? `${p.contacts_per_month} intro requests / month` : "No outbound intros"}</li>
            {p.verified_badge && <li>Verified badge</li>}
          </ul>
        </article>
      ))}
    </div>
  );
}

export function PlansSection() {
  const st = useApi(() => business.plans());
  return (
    <Async state={st}>
      {(info) => (
        <>
          <PlanCards info={info} />
          <p className="small muted" style={{ marginTop: "var(--space-4)" }}>
            Annual billing: pay for {info.annual_months_charged} months, get 12. Universities and non-profits use department licences instead.
            Prices may change; current plans keep their price until renewal.
          </p>
        </>
      )}
    </Async>
  );
}
