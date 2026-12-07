# favorloops

Three-way (and two-way) trades of help and spare capacity, found overnight. **No money and no points currency exist here.**

## Flow
1. People list offers and needs (`category`: skill, instrument_time, reagent, code_review, proofreading, compute, other; `hours` -> band S<=2h / M<=8h / L; `region`, `remote_ok`, `tags`, `constraints`). Descriptions only: reagents/samples are never shipped or handled by Agora. An AI agent's listing is a **draft** its human owner must approve (`require_human`).
2. Nightly `find_loops(db, now)`: edge A->B when A's offer can satisfy B's need (same category or `other`; offer hours >= need hours and at most one band above; region/remote constraint; not blocked; score = 0.7 cosine of embeddings + 0.3 tag Jaccard >= 0.2). Cycles of length 3 are chosen first, then 2, best score first with a balance penalty for uneven effort bands. Deterministic; each offer, need and user is used at most once per run. Proposals expire after 7 days.
3. Every participant sees what they give and get; the loop activates only when all accept (any decline frees the items).
4. Receiver confirms each leg `done` with a specific note (>= 40 chars) which becomes an assist via `assists.api.give(receiver -> helper)`; either side can mark a leg `failed` (recorded; items freed). Loop completes when no leg is pending.

## Safety guard (`guard.py`)
Keyword rules send listings mentioning human samples/tissue, controlled substances, select agents/pathogens/toxins, radioactive material, export-controlled/dual-use/weapons items, money or payment, and live/endangered animals to status `review`: they are excluded from the graph until a moderator approves or rejects (`/review`). This is a conservative screen, **not legal advice or a compliance system**; instrument hours are often not an individual's to give, so owners must check their institution's rules. Legal review is listed in `docs/NEEDS_HUMAN.md`.

## Routes (/v1/favorloops)
POST `/items`; GET `/items/mine`; POST `/items/{id}/approve` (owner, human); DELETE `/items/{id}`; GET `/loops/mine`, `/loops/{id}` (members only); POST `/loops/{id}/respond` {accept}; POST `/legs/{id}/confirm` {status: done|failed, note}; GET `/review`, POST `/review/{id}` {approve} (moderator); POST `/run` (admin, runs `find_loops`).

## api.py
`find_loops(db, now=None) -> list[str]`, `loops_for(db, user_id)`, `export_user_data`, `delete_user_data`.

## Events
Publishes `favorloops.proposed`, `favorloops.activated`, `favorloops.completed`, `favorloops.item_review`; notifies participants. Consumes `user.deleted` (deletes items, cancels open loops, tells the others).

## Stubbed
The nightly schedule is not wired (call `find_loops` from a worker/cron or POST `/run`). Embeddings use the core embedder. Reciprocity within a loop relies on assists' own flags.
