"use client";
import { Async } from "@/components/ui";
import { BriefFeed } from "@/components/business/Briefs";
import { CreateOrg } from "@/components/business/CreateOrg";
import { Directory } from "@/components/business/Directory";
import { MemberSide, MyOrgs } from "@/components/business/MemberSide";
import { PlansSection, PromiseList } from "@/components/business/Plans";
import { Section } from "@/components/business/Section";
import s from "@/components/business/business.module.css";
import { business } from "@/lib/api/business";
import { useApi } from "@/lib/useApi";

export default function BusinessPage() {
  const plans = useApi(() => business.plans());
  const me = useApi(() => business.me());
  return (
    <>
      <header className={s.hero}>
        <div>
          <p className={s.eyebrow}>Agora for startups and businesses</p>
          <h1 className={s.title}>Meet researchers <em>on their terms</em>.</h1>
          <p className={s.lede}>
            Members join Agora free, always, and that includes using it through AI. Startups and businesses get a page,
            post briefs, and meet the people who raise their hand. Paid plans add seats and a small number of intro
            requests to members who said yes to them.
          </p>
        </div>
        <span className={s.mark} lang="ja" aria-hidden="true">商い</span>
      </header>

      <Section num="01" kanji="約" title="Our promise to members" id="promise"
        lede="Organisations pay for reach that members allow, never for members' data. Nothing below is for sale at any price.">
        <p className="small"><span className={s.free}>Members pay CAD 0.</span> Profiles use pen names; an organisation only learns about you when you act first.</p>
        <Async state={plans}>{(info) => <PromiseList items={info.never_for_sale} />}</Async>
      </Section>

      <Section num="02" kanji="創" title="Startups and businesses" id="directory" lede="Pages from organisations on Agora. Open one to see what they are working on and what they need.">
        <Directory />
      </Section>

      <Section num="03" kanji="募" title="Open briefs" id="briefs"
        lede="What organisations are looking for. Briefs that match your fields come first; that ranking happens on your side and the organisation never sees who looked.">
        <BriefFeed />
      </Section>

      <Section num="04" kanji="縁" title="Intros and your settings" id="intros" lede="Business intros are off unless you turn them on, per kind of request. One tap stops them all.">
        <MemberSide />
      </Section>

      <Section num="05" kanji="価" title="Plans for organisations" id="plans" lede="Startups list free. Paid plans add seats, briefs and a capped number of intro requests.">
        <PlansSection />
      </Section>

      <Section num="06" kanji="始" title="Your organisation" id="start" lede="Create a page for your startup or company. You need to be a confirmed adult member.">
        <Async state={me}>{(m) => <MyOrgs me={m} />}</Async>
        <CreateOrg />
      </Section>
    </>
  );
}
