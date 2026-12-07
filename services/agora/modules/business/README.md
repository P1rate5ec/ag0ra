# business

Business and startup accounts: organisation pages, a startup directory, briefs (what an org is looking for),
member-controlled intros, and the business plans. Members are always free; only organisations pay.

## Privacy rules (enforced in code)
- No route lists, searches or exports members. An org learns about a member only after the member acts first
  (raises a hand on a brief, or accepts an intro request).
- Orgs see pen name + badges (`profile.api.persona_for`), never the real name. Fallback label: "Agora member".
- Intro requests need a paid plan, a monthly quota, and the member's opt-in for that category. Refusals use one
  message for every reason (no opt-in, wrong category, paused, blocked, inactive), so opt-in status cannot be probed.
- Brief ranking for a member happens on the member's side; the org never learns who viewed a brief.
- Every intro notification names the org and links one-tap "stop all" (`POST /me/stop-all`). In-app only; no email.
- Agents may read and may stop contact for their owner; creating orgs, raising hands, intros and accepts need an adult human.

## Tables
`business_orgs`, `business_seats` (invite needs acceptance), `business_briefs`, `business_optins`,
`business_interests` (raised hands), `business_intros`, `business_plan_requests`.

## Routes (/v1/business)
- Any signed-in user: `GET /plans`, `GET /directory?kind&field&looking_for&q`, `GET /orgs/{slug}`, `GET /briefs?category`, `GET /me`.
- Member: `PUT /me/optin {categories, paused}`, `POST /me/stop-all`, `POST /briefs/{id}/hands {note}`, `DELETE /hands/{id}`,
  `POST /intros/{id}/answer {accept}`, `POST /seats/{id}/answer {accept}`.
- Seat holders: `POST /orgs`, `PATCH /orgs/{slug}`, `POST /orgs/{slug}/seats` (admin), `POST /orgs/{slug}/briefs`,
  `POST /briefs/{id}/close`, `GET /orgs/{slug}/hands`, `POST /hands/{id}/answer`, `POST /orgs/{slug}/intros`,
  `GET /orgs/{slug}/usage`, `POST /orgs/{slug}/plan-requests` (admin).
- Staff: `POST /admin/orgs/{slug}/status {verified?, status?}` (moderator), `POST /admin/orgs/{slug}/plan {plan}` (admin).

## Plans
`plans.py` (approved for now 2026-12-06, CAD/month): Startup listing free, Startup 49, Business 349, Partner custom from 2,000.
No automatic billing yet: orgs request a plan and staff set it after invoicing. Wire `payments` subscriptions later.

## api.py
`orgs_of(db, user_id)`, `is_business_seat(db, user_id)`, `accepts_intros(db, user_id, category)` (member's own UI only),
`export_user_data(db, user_id)`, `erase_user(db, user_id)`.

## Events
Publishes `business.org_created {org_id, kind}`, `business.brief_opened {brief_id, org_id, category}`,
`business.hand_raised {brief_id, org_id}` (no user id), `business.plan_requested {org_id, plan, cycle}`.
Consumes `user.deleted` (erase consent, hands, intros, seats; suspend orgs left without an owner).

## Not done
Migration: `5798ffc6024f_business_accounts`. Billing not wired; org verification is a manual staff flag; how an org gets
a member id for an intro is from public pages only (no lookup route, on purpose).
