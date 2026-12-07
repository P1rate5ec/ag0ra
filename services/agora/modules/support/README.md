# support

Help desk: members (and, for sign-in trouble only, signed-out visitors) open tickets; staff answer from a queue.
Free-speech policy: no content filter on tickets, only length limits (subject 3-200, body 10-5000 characters) and a
daily cap.

Categories: `account`, `security`, `safety`, `billing`, `bug`, `feature`, `privacy`, `other`. A `privacy` ticket
needs `privacy_kind` (`access`, `correct`, `delete`, `withdraw_consent`; PIPEDA requests) and gets `due_by` =
created + 30 days; the staff queue lists those first. Statuses: `open` (waiting on staff), `waiting` (waiting on the
member), `closed`. A member reply reopens a closed ticket.

## Routes (`/v1/support`)
- `GET /categories` (public)
- Member (`MemberHuman`: human, passed the age check): `POST /tickets {category, subject, body, privacy_kind?}`
  (201; 429 after `AGORA_SUPPORT_DAILY_CAP`, default 5, per 24 h), `GET /tickets` (`{items}`), `GET /tickets/{id}` (with
  messages; staff author ids hidden), `POST /tickets/{id}/reply {body}`, `POST /tickets/{id}/close`.
- Signed out (no auth): `POST /contact {email, subject, body, category="account"}`. Only `account` (locked out,
  can't sign in); any other category is 401. Capped at `AGORA_SUPPORT_SIGNED_OUT_DAILY_CAP` (default 3) per 24 h
  per sender key and per email. The sender key is an HMAC (server secret) of the IP's /24 or /48 prefix; the raw
  IP is never stored.
- Staff (`require_moderator`): `GET /queue?status=open&category=` (`{items}`), `GET /queue/{id}`,
  `POST /queue/{id}/reply {body, status="waiting"}` (notifies the member, kind `support.reply`; for a signed-out
  ticket sends an email through `mailer.py`), `POST /queue/{id}/status {status}`.

## api.py
- `export_user_data(db, user_id)` (used by the account data export), `open_ticket_count(db, user_id)`.

## Events
- Publishes `notify` (via `core.notify`) on staff reply. Consumes `user.deleted` (erases the member's tickets).

## Not done
- `mailer.py` has only a recording fake: replies to signed-out tickets are not really emailed yet (NEEDS_HUMAN).
- Signed-out contact emails are kept with the ticket; no automatic purge job yet.
