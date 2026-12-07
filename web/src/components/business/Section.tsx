import type { ReactNode } from "react";
import s from "./business.module.css";

/** A numbered section with a single-kanji mark, ryoku-style. The kanji is decorative; the heading carries the meaning. */
export function Section({ num, kanji, title, lede, id, children }: { num: string; kanji: string; title: string; lede?: string; id?: string; children: ReactNode }) {
  const hid = id ? `${id}-title` : undefined;
  return (
    <section className={s.section} aria-labelledby={hid} id={id}>
      <div className={s.sectionMark} aria-hidden="true">
        <span className={s.kanji} lang="ja">{kanji}</span>
        <span className={s.num}>{num}</span>
        <span className={s.rule} />
      </div>
      <div>
        <h2 className={s.sectionTitle} id={hid}>{title}</h2>
        {lede && <p className={s.sectionLede}>{lede}</p>}
        {children}
      </div>
    </section>
  );
}
