# staffaudit

Staff access audit (OPSEC P1-7). Every admin/moderator route that reads or changes a specific member's data writes
a row in `staffaudit_access` in the same transaction (if the row cannot be written, the staff action fails too).
Members see accesses to their own data; the public sees monthly counts. Routes that would show member private content
must go through break-glass (reason, and with `AGORA_STAFF_TWO_PERSON=1` a second staff approval).
Policy and design decisions: `docs/security/STAFF_ACCESS.md`.

## Tables
- `staffaudit_access`: staff_user_id, role (admin|moderator|staff), action (`<module>.<verb>`), subject_user_ids, resource_type/id, reason, break_glass_id, at. Append-only (no update/delete route).
- `staffaudit_subjects`: (access_id, subject_user_id) index so a member's entries can be listed.
- `staffaudit_breakglass`: requester, action, subjects, resource, reason, status (pending|approved|denied), approver, expires_at, used.

## Routes (under /v1/staffaudit)
- `GET /me` (human): accesses to my data: at, staff **role**, action, resource_type, reason_given, break_glass. Not the staff identity, not the reason text.
- `GET /transparency` (public): total, counts by month and action, break-glass counts by month and status. No ids.
- `GET /log` (admin): full log with staff ids and reasons; reading it is itself logged.
- `POST /break-glass` (human moderator/admin): request access {action, subject_user_ids, resource_type, resource_id, reason>=10}.
- `GET /break-glass` (human staff): pending, unexpired requests made by others.
- `POST /break-glass/{id}/approve|deny` (human staff, not the requester, before expiry). Approval valid AGORA_STAFF_BREAK_GLASS_TTL_MINUTES (default 15, max 60).

## api.py
- `record(db, principal, action, subject_ids=(), resource=None, reason="")` -> StaffAccess. `resource` is (type, id), "type:id" or None. Non-user ids are dropped.
- `audited(db, principal, action, result, resource=None, reason="", subject_ids=())` -> result: records with subjects taken from member-id keys in the result (user_id, reporter_id, requester_id, seller_id, buyer_id, author_id, owner_id, subject_id, *_user_id ...). One-line auditing for staff routes.
- `break_glass(db, principal, action, subject_ids, resource, reason, grant_id=None)` -> StaffAccess: gate for routes showing member private content (400 without reason, 403 without a matching approved grant when two-person is on).
- `accesses_for(db, user_id)` -> list (for account exports).
- `two_person_on()`.

## Events
None published or consumed.
