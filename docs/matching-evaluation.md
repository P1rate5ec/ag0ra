# Matching evaluation (held-out first-time co-authors)

**Status (2026-12-09): no real measurement has been made.** The harness is built and tested on synthetic data
only. From the build container, `api.openalex.org` and `huggingface.co` were both refused by the egress proxy
(HTTP 403 on CONNECT), and `fastembed` is not installed there. Until the run below is done on real data, matching
must not be called "working" or "proven".

Code: `services/agora/modules/matching/evaluation/`. Tests: `services/tests/matching/test_eval_*.py`.

## What it measures

Can Agora's matching find the people a researcher *will* work with, from what they had published *before*?

1. Take a dataset of authors with their works (title, abstract, topics, year, co-author keys).
2. Pick a cut-off year. Fingerprints are built **only from works before the cut-off**.
3. For each author ("query"), the positives are the people in the pool they co-write with **for the first time**
   in `[cutoff, cutoff + horizon)` (default horizon 2 years).
4. Ask production matching for suggestions and check where the positives rank.

Metrics per query, averaged over queries, each with a 95% **cluster-bootstrap** interval (1000 resamples by
default; see "How to read" for why clusters, not queries, are resampled):

| metric | meaning |
|---|---|
| recall@10 | share of the query's positives among the 10 suggestions a member is shown (`suggestions(limit=10)`) |
| recall@20 | the same with `limit=20` |
| MRR | 1 / rank of the first positive in the whole re-ranked list (`limit` = every candidate) |
| nDCG@10 | rank-weighted hits in the top 10, normalised by the best possible |

Systems compared on the same queries and the same candidate pool:

| system | what it is |
|---|---|
| `random` | candidates in random order (expectation over 20 seeded orders) |
| `random-same-field` | candidates sharing the query's primary OpenAlex field first, random within each group |
| `hashing` | production path with the offline word-hashing stand-in (`HashingEmbedder`, the dev default) |
| `model` | production path with the real model (`AGORA_EMBEDDING_MODEL`, e.g. `nomic-ai/nomic-embed-text-v1.5`, 256 dims) |

Paired differences (`model - random-same-field`, `model - hashing`, ...) are cluster-bootstrapped on the same
queries, which is the right way to compare systems.

### The real code path, not a re-implementation

For `hashing` and `model` the harness calls the production functions: `fingerprint.refresh` (text assembly,
`MAX_WORKS`, labels, embedding through `agora.core.embeddings`) and `service.suggestions` (`nearest` retrieval with
its `POOL_FACTOR` cut, exclusions, hard rules, `ranking.features`, `ranking.score`, weights read from the database).
The model runs through the production `FastEmbedEmbedder` (same prefix and Matryoshka truncation). Only the
cross-module boundary `matching.deps` is substituted, as the module's own tests do: each author is a member with
imported works and an empty profile, nobody blocked, no goals or languages. A test spies on
`service.suggestions` and `fingerprint.refresh` to prove they are what gets scored.

Embeddings are computed in batches: a first pass records the exact texts production asks to embed, they are
embedded once, then the real pass serves them from that cache (cache misses are counted and reported).

Isolation: a private in-memory SQLite database; nothing is committed (so no event leaves the process even where
Redis is configured); the global engine, `deps` and the embedder are restored afterwards.

### Leakage controls

- Works dated on or after the cut-off never reach a fingerprint (tested with a marker token in post-cut-off
  abstracts). Undated works are dropped.
- Shared post-cut-off papers therefore appear in neither fingerprint.
- **Prior co-authors** (shared any pre-cut-off work, any team size, seen from either side, or the same work id in
  both lists, which catches truncated author lists) are never positives. In the main run they are treated as
  existing Agora connections, so production's own connection filter removes them from the candidates.
  They are reported separately in "Known collaborators": a second run with nobody connected, scoring how prior
  co-authors rank and how new co-authors fare when known collaborators compete for the same slots.
- Positives come only from works with at most `--max-team` (25) authors: consortium papers say little about who
  should meet.
- A positive with no pre-cut-off work has no fingerprint and cannot be ranked by any system; it is counted
  (`n_unreachable_positives`) and left out, so all systems are scored on the same positives.
- The co-author ranking feature only sees pre-cut-off co-author keys. Sharing a third co-author before the
  cut-off is legitimate signal, not leakage.

## How to run

All commands from `services/` (or inside the API container, where the package is installed).

```bash
# 1. Harness check only (synthetic; numbers mean nothing about quality)
python -m agora.modules.matching.evaluation evaluate --synthetic --out /tmp/eval-synthetic

# 2. Build a dense OpenAlex slice (network; cached under ~/.cache/agora-matching-eval, outside git)
#    The API key and the contact address are read from the integrations settings (the module's own
#    environment variables, see `integrations/settings.py`); `--mailto` overrides the contact address. Never pass
#    keys on the command line. The CLI prints whether a key is configured, never the key.
python -m agora.modules.matching.evaluation build-dataset --mailto ops@<real domain> \
    --terms "bioinformatics,computational biology" --years 2016-2023 --authors 300 \
    --out ~/.cache/agora-matching-eval/datasets/compbio.json

# 3. Evaluate (cut-off defaults to the dataset's hint: the last `horizon` years of the slice, here 2022)
AGORA_EMBEDDING_MODEL=nomic-ai/nomic-embed-text-v1.5 \
python -m agora.modules.matching.evaluation evaluate \
    --dataset ~/.cache/agora-matching-eval/datasets/compbio.json --out ./eval-compbio
```

Outputs: `result.json` (summaries, per-field breakdowns and diagnostics; no per-person data) and
`report.md` (dataset slice, date, candidate pool size, model and dimension, every metric with its interval,
limits). Re-running `build-dataset` reads the HTTP cache; `--offline` refuses any request the cache cannot answer.

Useful options: `--systems random,random-same-field,hashing,model`, `--max-queries N` (deterministic sample),
`--horizon`, `--max-team`, `--min-pre-works`, `--bootstrap`, `--seed`, `--no-prior-check`, `--topic-ids T...`,
`--max-works N` (build-dataset: hard limit of works fetched per author, default 1000).

```bash
# 4. Is long fingerprint text silently truncated? (needs fastembed and the model; skips with a message otherwise)
AGORA_EMBEDDING_MODEL=nomic-ai/nomic-embed-text-v1.5 \
python -m agora.modules.matching.evaluation evaluate --dataset <dataset.json> --check-truncation --out ./eval-trunc
```

`--check-truncation` is a diagnostic only (nothing is scored). For a sample of fingerprint texts (the exact strings
production embeds, `--truncation-sample`, default 100) it prints token counts (median, p95, max) against the
tokenizer's maximum length, the share over that maximum, and the cosine between the embedding of the full text and
of the text cut to its first 512 tokens; `truncation.json` is written to `--out`. A model that cuts at 512 itself
gives a cosine near 1 by construction: then only the token counts show how much of the tail it never sees. The
pure parts are unit-tested; reading the real tokenizer out of fastembed is **unverified** (no model here).

Builder details: it resolves the terms to OpenAlex topics (`/topics?search=`), counts authors on slice works
(`primary_topic.id` + `publication_year` filter, small teams only) **in the years before the cut-off only** (the
held-out window never decides who is evaluated), keeps the most active `--authors`, then fetches each one's
**complete** history with its own cursor-paged `/works?filter=author.id:...` calls (200 per page, at most
`--max-works`). Each author record stores `n_works_fetched`, `n_works_total` (OpenAlex's count) and
`history_complete`. A history is complete only if the cursor ran out and the fetched count reaches OpenAlex's count.
Authors with an incomplete history stay in the file but are removed from the pool at evaluation (not queries, not
candidates, not positives) and counted in the report; this matters because the integrations client stops at 3 pages
of 100 works, and a missing pre-cut-off work can hide a prior co-author. It sends at most one request per 0.2 s,
retries 429/5xx with backoff, and stops at once on a 403 or a proxy refusal. It stores public bibliographic data
only (work id, DOI, title, abstract, year, topics, co-author keys, author OpenAlex id / ORCID iD): no names,
affiliations or e-mail addresses. Do not commit datasets or caches.

**Credentials.** The integrations module owns them: `integrations.clients.openalex_auth_params()` returns the
`api_key` and `mailto` query parameters. The harness adds them to each request itself (that function is the only
public way to get them; it does not call the client's private `_get`), so they ARE in the URL of every request that
leaves the process. The transport only strips them from the cache key and cache file. Every harness error is built
from status, path and a query string with the secrets removed, raised without a chained exception; a scrubbing
filter on the httpx loggers and the repo's log redaction (installed by the CLI) cover log lines. A test forces a 400
with a fake key and checks the exception, traceback, logs, stdout and stderr. The client object comes from one
function, `_client()`, which uses `integrations.api.openalex_client` when it exists.

**Hosts that must be allowed** for a real run: `api.openalex.org` (dataset) and, for the model download, the
Hugging Face hosts fastembed uses (`huggingface.co` plus its file CDN; the exact CDN hostnames are unverified).
Alternatively run on the test server, where fastembed and the model are already installed and cached.

The synthetic fixture (`evaluation/synthetic.py`) is generated from `random.Random(seed)`: made-up words per field
and topic, labs of two that co-write before the cut-off, one new collaboration per author after it (some
cross-field), a marker token in some post-cut-off abstracts. Same seed, byte-identical dataset
(`python -m agora.modules.matching.evaluation synthetic --seed 7 --out fixture.json`). Because same-topic people
share words by construction, any word-overlap ranker wins on it: **synthetic results check the harness, never
quality.**

## How to read a report

- **Pool size first.** Random recall@10 is about 10 / pool. A recall@10 of 0.3 is strong with 1,000 candidates and
  weak with 30. Compare against the `random` row of the same report, never across reports with different pools.
- **The bar to beat is `random-same-field`**, not `random`: "suggest people in my own field" is free. The model
  must also beat `hashing`, or the model is not paying for itself.
- **Read intervals, not means.** If a paired difference's interval contains 0, the two systems are not
  distinguishable on this data.
- **Why clusters.** Queries are not independent: each positive pair is scored from both sides, a paper with several
  authors yields a clique of pairs, and one shared positive links the queries that retrieve it. The headline
  interval therefore resamples connected components of the positive-pair graph (all queries linked through a
  positive pair move together) and takes the mean over the drawn queries. This is the conservative natural unit; if
  the graph is one big component the interval collapses and `n_clusters` says so (fewer than 10 clusters: the
  report warns that intervals are unreliable). The old per-query interval is kept in `result.json` as
  `lo_query`/`hi_query` and printed once in the report, labelled "naive, comparison only": it is too narrow. Neither
  interval captures dependence through the single shared candidate pool, so even the cluster interval is somewhat
  optimistic.
- **Authors excluded for an incomplete history** are listed in the Authors line; a large share means the slice is
  dominated by very prolific authors and the evaluated pool is not representative of them.
- **Per field**: fields with few queries have wide intervals; do not read much into them.
- **Same-field vs cross-field positives**: recall@10 split by whether the positive shares the query's primary
  field. Cross-field positives are the product's point but are rare in co-authorship data.
- **Diagnostics**: `share_top10_equal_to_full_rerank_top10` below 1 means the retrieval cut (`limit * 5 + 10`
  nearest by cosine) hides candidates that the full re-ranking would put in the top 10.
  `full_rerank_recall@10` shows what recall@10 would be without that cut.
- **Known collaborators**: prior co-authors should rank high (sanity); if new co-authors fall a lot in the cold
  network run, known collaborators crowd out discovery until people connect.

## Proposed pass bar (PROPOSAL, for the owner to confirm)

On a dense real slice with at least 300 authors and at least 100 scored queries, using the model that production
runs:

1. `model - random-same-field`: lower bound of the 95% interval above 0 for recall@10 **and** MRR.
2. `model` recall@10 at least 2x `random-same-field` recall@10 (point estimates).
3. `model - hashing`: lower bound above 0 for MRR (otherwise the model is not justified over the stand-in).
4. No field with at least 20 queries where the model's recall@10 point estimate is below `random-same-field`.
5. Repeated on a second, different slice (e.g. a social-science slice) with the same conclusions.

Passing this bar would mean "matching finds future collaborators better than trivial heuristics". It would still
not mean "matching is good": that needs design-partner ratings (proposal: at least 10 partners each rate their
top 5 suggestions; at least 60% rated "worth a conversation").

## Results so far (2026-12-10, test server, real OpenAlex data)

Full reports: `docs/matching-eval-results/2026-12-10-compbio/` and `.../2026-12-10-compchem/`. Two dense slices of
300 authors (computational biology: 81 scored queries; chemical physics: 93), cut-off 2022, recall@10 with 95%
cluster-bootstrap intervals. Random picks score about 0.04.

| system | comp bio | chem physics |
|---|---|---|
| word-overlap stand-in (hashing) | 0.234 [0.138, 0.393] | 0.238 [0.108, 0.375] |
| real model, first 512 tokens only | 0.088 [0.000, 0.162] | 0.200 [0.112, 0.302] |
| real model, 512-token chunks averaged | 0.185 [0.109, 0.339] | 0.182 [0.067, 0.260] |
| random within the same field | 0.037 | 0.058 |

Verdict against the proposed bar: matching clearly beats trivial picks (bar items 1, 2 and 4 hold for the model
variants that were run), but the real model is **not** shown to beat the word-overlap stand-in (item 3 fails on
both slices; the differences are within noise), both slices have fewer than 100 scored queries, and the second
slice is not a different discipline (item 5 open). So: "better than random, not yet better than word overlap".

Ranking defect found on the test server the same day: the model's random-pair cosine is high (unrelated texts
score about 0.6), so the fixed bonuses, mainly cross-field, outweigh real similarity (a same-field near-twin at
0.93 ranked below twenty cross-field strangers). `ranking.calibrate` now rescales similarity against a per-model
floor (`SIMILARITY_FLOORS` in `agora/core/embeddings_local.py`). The floor is still 0 (no change in behaviour)
until the run with `--vector-cache` reports the random-pair cosine and a `--sim-floor` rerun shows the effect;
that run was in progress on the test server at the end of 2026-12-10 (`/tmp/eval/out/compbio-model`).

What changed because of it: fingerprint texts are long (median 6,000 to 7,600 tokens; 98 to 100% exceed 512
tokens, 13 to 31% exceed the model's 8,192 limit), and one full-length pass was OOM-killed at 10 GB. Production
now embeds long texts as 512-token chunks averaged (`agora/core/embeddings_local.py`), the variant that measured
best among the model runs and that bounds memory. Next: run the chunked model on the second slice and on a
non-science slice with 100+ queries, try a hybrid score (model + word overlap), then design-partner ratings.

## Limits

- Co-authorship is a proxy for "should meet". Good matches who never co-write count as misses; some co-authorships
  come from shared labs or funding rather than shared ideas.
- It cannot measure serendipitous cross-field matches, which are the product's point.
- Authors are represented by imported works only: empty profiles, default ranking weights (no learned weights),
  no blocks, goals or languages. Profile text, outcomes and the hard rules of real members are not exercised.
- Only co-authors inside the sampled pool can be positives (`n_out_of_pool_future_coauthor_keys` shows how many
  are invisible). Numbers depend on the slice and the pool size.
- OpenAlex topic labels are assigned retrospectively; slight leakage through labels cannot be ruled out.
- Works are dated by publication year, not by full date.
- Histories: authors whose OpenAlex history cannot be fetched completely (more than `--max-works` works, or a count
  mismatch) are excluded as queries and as positives. Without this, missing pre-cut-off works could hide prior
  co-authors and count known collaborators as first-time positives. The cost: very prolific authors are
  under-represented.
- Selection: authors are chosen from works dated before the cut-off only, so the held-out window cannot decide who
  is evaluated. The pool is still a dense slice of a few topics, chosen by activity.
- Intervals: cluster bootstrap over positive-pair components; the shared candidate pool still makes them somewhat
  optimistic.
- Unverified: OpenAlex `/topics?search=`, `primary_topic.id`, `author.id` filter shapes, the `select=` field list
  and `meta.count` were written from the public docs; the builder has only run against a mock.

## Production defects noticed while building this (not fixed here)

1. `services/agora/modules/matching/fingerprint.py:77` with `services/agora/modules/integrations/clients.py:110-113`:
   a work's `coauthor_keys` include the member's own key, so the fingerprint's co-author set contains the member.
   Two people who co-wrote one paper with nobody else get `_n_coauthors == 2` and the line "You share 2
   co-authors" (reproduced by running `ranking.features` / `why_line`). Fix: drop the member's own key(s).
2. `services/agora/modules/matching/ranking.py:151-153`: the co-author count in "why you match" is shown
   whatever the viewer may see of the other person (it appears with `visible={}` and with `visible=None`), unlike
   methods/topics/fields, which fail closed (audit N4). It is derived from imported works, which have no
   visibility setting. Decide whether imported works count as visible to other members; until then this names
   something about the other person that no visibility check covers.
3. `services/agora/modules/matching/service.py:76-90`: retrieval takes `limit * 5 + 10` nearest by cosine before
   re-ranking and before the per-pair filters (`pair_allowed`, pending, younger-member). Strong method/topic/
   co-author overlap cannot pull in anyone outside that cosine pool, and filtered candidates use up pool slots, so
   fewer than `limit` cards can come back while eligible people exist. The harness reports how often this changes
   the top 10.
4. `services/agora/modules/matching/fingerprint.py:62,70-76`: imported works' titles and abstracts are embedded and
   their OpenAlex topics/fields become labels for everyone not fully `hidden_from_matching`; per-field privacy
   (`matchable_profile`) does not apply to works. This may be intended (importing is consented), but it is not
   covered by the per-field visibility promise; worth an explicit owner decision.
5. Measured 2026-12-10 and fixed (see "Results so far"): `fingerprint.py:84` concatenates profile text and up to 30 abstracts into one string. If the
   model's tokenizer truncates (fastembed models commonly cut at 512 tokens), only the profile and the newest one
   or two works shape the vector. The real-model run should check this (e.g. compare with averaging per-work
   vectors).
