# surveys

Polls and surveys for Agora. Members answer for free. Polls inside your own group are free. Posting an Agora-wide
survey to members in a field costs **CAD 5** (the founder, 2026-12-06; up to 300 responses, open 30 days). Surveys can also
be **sponsored** (ads): labelled "Sponsored", show the sponsor's name, and are reviewed by Agora before going live.
Anyone who can see a survey can like, dislike or comment on it.

## Kinds
- `audience: "group"`: anonymous poll inside one group. Free. Any member can create one. Results only after it closes.
- `audience: "agora"`: shown to opted-in members whose fields/topics/interests match `targeting`. Paid. Needs consent text.
- `sponsored: true` (agora only): a survey-ad. Needs `sponsor_name`. After payment it waits in the review queue
  (`status: in_review`); a moderator approves (goes live) or refuses (refunded). See `ads.py` and `docs/surveys/AD_POLICY.md`.

## Privacy model
- Respondents must opt in (`PUT /prefs {opted_in: true}`, off by default). Sponsored surveys can be hidden (`show_sponsored`).
- Targeting is computed server-side for the viewer only. Owners get a coarse reach bucket ("fewer than 25", ...), never counts or names.
- Answers (`surveys_responses`) carry no user id, group id or timestamp. The only link is `respondent_tag`, an HMAC
  of (per-survey salt, user id) with the server secret, so a DB dump alone does not reveal who answered.
  Reactions and reports use the same kind of tag. Comments store the author id (for removal) and show the pen name only.
- Owners see aggregates only: nothing until `min_k` answers (default 10, min 5; group polls min 3); Agora surveys
  release in batches of 5 (no differencing one answer); options chosen by 1-2 people show "fewer than 3";
  numbers show mean/median/quartiles only. Text answers are shown shuffled and unattributed above K.
- Raw rows are exportable only after close and only if `raw_export` was set (respondents see this before answering).
  CSV cells are escaped against spreadsheet formula injection. Attention-check answers are dropped.
- Respondents can withdraw their answers until the survey closes. Owners can delete a survey and all data at any time.
  Data is erased `retention_days` after close (default 365, max 3 years). Account deletion erases the person's answers too.
- Respondents never see the owner's real identity (pen name, or "An Agora research team"; ads show the sponsor name).

## Research ethics fields
`consent_text` (required for Agora-wide), `ethics {board, protocol_id, approved, institution, contact}` (approval
claims need board + protocol id), `raw_export`, `retention_days`. The JSON export includes the full survey record
(consent, ethics, questions, targeting, open/close dates) for REB/IRB files.

## Anti-spam and anti-bot
Posting costs money (deterrent; 18+ because it is a payment) and is limited to 3 live surveys per owner. Respondents: human, passed the age check, active,
account at least 7 days old (Agora-wide), one answer per survey, at least 2 s per question between opening and
submitting, at most 20 answers a day, optional attention-check questions (failures are excluded from results).
AI agents cannot create, publish, answer, react or comment. 3 reports pause a survey for moderator review.
All text passes `moderation.api.check_text` (threats and scams wordlist, link/contact spam).

## Routes (`/v1/surveys`)
- `GET /pricing`
- `POST ""` {audience, group_id, title, description, questions, targeting, consent_text, ethics, raw_export,
  retention_days, min_k, sponsored, sponsor_name} -> 201 draft. `GET /mine`. `GET|PATCH /{id}` (owner; PATCH drafts only).
- `GET /{id}/reach` (owner) coarse bucket. `POST /{id}/publish` (owner) -> 200 live / in_review, or **402** with a
  hosted checkout to top up the wallet (team surveys pay from the group wallet, group admins only). Publish again after paying.
- `POST /{id}/close`, `DELETE /{id}` (owner). `GET /{id}/results` (owner). `GET /{id}/export?format=json|csv` (owner, closed).
- `GET /available` surveys I can answer. `GET /{id}/take` (starts the timer). `POST /{id}/answers` {consent, answers}.
  `DELETE /{id}/answers/mine` withdraw. `POST /{id}/report` {reason}.
- `GET|PUT /prefs` {opted_in, interests, show_sponsored}.
- `POST /{id}/reaction` {value: like|dislike|none}. `GET|POST /{id}/comments`. `DELETE /comments/{cid}` (author or
  moderator; owners cannot remove critics). `POST /comments/{cid}/report`.
- Moderators: `GET /review/queue`, `POST /{id}/review` {decision: approve|reject, reason: incites_violence|illegal, note},
  `POST /{id}/moderate` {action: restore|remove} for reported surveys.

## api.py
- `is_opted_in(db, user_id) -> bool`
- `close_due(db, now=None) -> int`, `purge_expired(db, now=None) -> int`; `PERIODIC_JOBS` runs them (10 min, daily).
- `export_user_data(db, user_id) -> dict`, `delete_user_data(db, user_id) -> None` (also wired to `user.deleted`).

## Events
Publishes `surveys.ad_reviewed` {survey_id, decision, reason, reviewer_id}; `notify` kinds `surveys.group_poll`,
`surveys.paused`, `surveys.ad_approved`, `surveys.ad_rejected`. Consumes `user.deleted`.

## Known limits
- Price via env `AGORA_SURVEYS_PRICE_MINOR` (500) / `AGORA_SURVEYS_AD_PRICE_MINOR` (defaults to the same) / `AGORA_SURVEYS_CURRENCY` (CAD).
  Payments only ever ran against the fake provider: no real money has moved.
- Withdrawal, export and deletion scan surveys per user (O(surveys)); fine for a prototype, index later.
- The server secret can link tags to users; whoever holds it (Agora ops) could de-anonymise. Rotating the secret breaks
  one-answer-per-person and withdrawal for open surveys.
- Commenting shows your pen name on a survey that was targeted at a field, which hints at your interests. The UI should say so.
- Web screens: `web/src/app/(app)/surveys` (answer, my surveys, builder, owner view with results and 402 top-up,
  moderator ad review). Respondents cannot list surveys they answered, so "withdraw" is offered right after
  answering only. No screen yet for the moderator `moderate` action on reported (paused) surveys: there is no API
  to list them. No mobile screens yet.
