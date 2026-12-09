"use client";

import { config } from "@/lib/config";
import { FEED_ENGINE, OTHER_COMPONENTS, SOURCE_OFFER_PATH } from "@/content/legal/licences";

/** Source code and licences (third-pass N20): the AGPL source offer for the feed engine plus the other notices. */
export function SourceOffer() {
  const offer = `${config.socialUrl}${SOURCE_OFFER_PATH}`;
  return (
    <article className="stack" aria-labelledby="licences-title">
      <h1 id="licences-title">Source code and licences</h1>
      <p>Agora is built on open-source software. This page lists it and tells you where to get its source code.</p>
      <section id="feed" aria-labelledby="feed-h" className="stack">
        <h2 id="feed-h">The feed</h2>
        <p>
          The Agora feed runs {FEED_ENGINE.name} {FEED_ENGINE.version}, licensed under the {FEED_ENGINE.licence}.
          You can get the complete source code of that release at <a href={FEED_ENGINE.upstream}>{FEED_ENGINE.upstream}</a>.
        </p>
        <p>
          Agora replaces a few of its files (English texts and e-mail layouts) and adds a style sheet and a script to its
          pages. Those files, and a notice listing exactly what changes, are at <a href={offer}>{offer}</a>.
        </p>
      </section>
      <section id="other" aria-labelledby="other-h" className="stack">
        <h2 id="other-h">Other components</h2>
        <ul>
          {OTHER_COMPONENTS.map((c) => (
            <li key={c.name}>{c.name} ({c.role}), {c.licence}: <a href={c.url}>{c.url}</a></li>
          ))}
        </ul>
      </section>
    </article>
  );
}
