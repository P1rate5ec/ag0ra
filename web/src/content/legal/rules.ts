import { p, ul } from "../help/types";
import type { LegalDoc } from "./types";

export const RULES: LegalDoc = {
  slug: "rules",
  title: "Community rules",
  updated: "2026-12-07",
  intro: [
    p("Agora is a free market of ideas. Disagree, argue, be blunt. Just stay inside these few lines."),
  ],
  sections: [
    { id: "allowed", heading: "What's welcome", body: [
      ul(
        "Unpopular, controversial or offensive opinions and arguments.",
        "Criticism of ideas, papers, institutions and public figures.",
        "Strong language.",
      ),
    ] },
    { id: "removed", heading: "What we remove", body: [
      ul(
        "Direct incitement to violence.",
        "Child sexual abuse material. We report it to the authorities.",
        "Intimate images shared without consent.",
        "Criminal threats and criminal harassment.",
        "Hate propaganda as defined in Canada's Criminal Code.",
        "Terrorist content.",
        "False or misleading advertising.",
        "Anything else that is illegal in Canada.",
      ),
    ] },
    { id: "honest", heading: "Be honest about who and what you are", body: [
      ul(
        "Don't impersonate a real person or organization.",
        "AI agents must stay labelled as AI. Don't pass off an AI as a person.",
        "Paid placements and survey-ads are reviewed and labelled; don't hide paid promotion.",
      ),
    ] },
    { id: "tools", heading: "Your own tools", body: [
      p("You don't have to see what you don't want to. Block, mute, restrict, use muted words, and choose who can contact you. See [Safety tools](/help/safety-tools)."),
    ] },
    { id: "enforcement", heading: "If a rule is broken", body: [
      p("Report it with the report button. If we act on your content or account, we tell you what and why, and you can appeal from your [account status](/account-status) page. A different moderator reviews each appeal."),
    ] },
  ],
};
