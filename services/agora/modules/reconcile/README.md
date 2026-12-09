# reconcile

Nightly comparison of Agora's state with the chat (Zulip) and feed (Mastodon) engines (audit H2/M8). Agora is the
source of truth; the engines are brought in line through the side-effect outbox (`agora/core/sideeffects.py`).

What it checks, each run:
- **Group channels**: every group with a chat channel. Members missing from the channel are added back; people who
  left or were removed in Agora but are still in the channel are removed. Uses `list_channel_members` on the chat
  bridge when it has one (only differences are queued); otherwise it queues an idempotent re-apply per group.
  Only people with an Agora membership row for that group are ever removed (bots and others are left alone).
- **Blocks**: `moderation.api.reconcile_engine_blocks` (chat mute + feed block for every Agora block; engine
  blocks Agora no longer has are lifted). Uses `list_muted` / `list_blocks` when the bridges have them, otherwise
  re-queues blocks whose engine call never completed.
- **Intro DMs**: `requests.api.reconcile_intro_dms` re-queues open pair interviews that still have no DM.

The job only reads from the engines. Every fix is an outbox row; its handler re-reads Agora's state when it runs.

## Job
- `reconcile.nightly` (daily), declared in `api.py` as `PERIODIC_JOBS`.

## Routes
- `POST /v1/reconcile/run` (admin): run now; returns the counts.

## api.py
- `run_nightly(db) -> dict`

## Side-effect kinds
- `reconcile.group_channel` `{group_id, add?: [user_id], remove?: [user_id]}` (absent lists mean "all").

## Events
None published or consumed.

## Real engines
The real bridges (`agora/modules/bridge/`) do not implement `list_channel_members`, `list_muted` or `list_blocks`
yet, so in production the job runs in re-apply mode. Zulip offers `GET /streams/{id}/members` (bridge bot key) and
Mastodon `GET /api/v1/blocks` (needs the member's token); adding them makes the job diff-based.
