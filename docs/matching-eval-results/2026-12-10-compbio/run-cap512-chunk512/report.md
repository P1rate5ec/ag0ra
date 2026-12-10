# Matching evaluation: held-out first-time co-authors

- Generated: 2026-12-10T00:42:04+00:00
- Dataset: OpenAlex primary topics Bioinformatics and Genomic Networks, Machine Learning in Bioinformatics, Genetics, Bioinformatics, and Biomedical Research; authors chosen by works in 2016-2021 (before the cut-off 2022); top 300 by those works (source: openalex, built 2026-12-09T23:59:26+00:00)
- Split: fingerprints from works before 2022; positives = first co-authorship in 2022-2023 on works with at most 25 authors; prior co-authors excluded (treated as existing connections).
- Authors: 300 in the file; excluded for an incomplete OpenAlex history: 13 (history not recorded, kept: 0); candidates with a fingerprint: 287; queries scored: 81 (of 81); positive pairs: 162.
- **Candidate pool per query**: max 284, mean 275.41, median 278, min 246. Random recall@10 is about 10 / pool.
- Positives per query: max 10, mean 2, median 1, min 1; unreachable positives (no pre-cut-off work): 0; future co-author keys outside the pool: 10972.
- Intervals: 95% percentile, cluster bootstrap (queries linked by positive pairs resampled together); lo_query/hi_query in result.json are the naive per-query interval, comparison only; 1000 resamples, seed 7; 12 clusters over 81 queries.

## Systems

| system | kind | model | dim | status |
|---|---|---|---|---|
| hashing | production | hashing-stand-in | 256 | ran |
| model-cap512 | production | nomic-ai/nomic-embed-text-v1.5 (first 512 tokens only) | 256 | ran |
| model-chunk512 | production | nomic-ai/nomic-embed-text-v1.5 (512-token chunks, vectors averaged) | 256 | ran |
| random | baseline | - | - | ran |
| random-same-field | baseline | - | - | ran |

## Metrics (mean [95% cluster-bootstrap CI])

Production rows: recall@10 and nDCG@10 come from `suggestions(limit=10)`, recall@20 from `limit=20`, MRR from the full re-ranked list.

| system | recall@10 | recall@20 | mrr | ndcg@10 |
|---|---|---|---|---|
| hashing | 0.234 [0.138, 0.393] | 0.360 [0.261, 0.577] | 0.173 [0.048, 0.204] | 0.133 [0.048, 0.162] |
| model-cap512 | 0.088 [0.000, 0.162] | 0.197 [0.100, 0.321] | 0.112 [0.025, 0.139] | 0.044 [0.000, 0.068] |
| model-chunk512 | 0.185 [0.109, 0.339] | 0.291 [0.175, 0.462] | 0.146 [0.033, 0.181] | 0.099 [0.039, 0.123] |
| random | 0.037 [0.028, 0.047] | 0.075 [0.064, 0.094] | 0.035 [0.022, 0.039] | 0.020 [0.013, 0.022] |
| random-same-field | 0.037 [0.027, 0.046] | 0.072 [0.057, 0.090] | 0.036 [0.023, 0.039] | 0.020 [0.013, 0.023] |

Naive per-query interval for recall@10 (treats queries as independent; comparison only, too narrow): hashing [0.160, 0.317]; model-cap512 [0.040, 0.143]; model-chunk512 [0.113, 0.263]; random [0.030, 0.044]; random-same-field [0.029, 0.044]

## Paired differences (same queries)

| system | recall@10 | recall@20 | mrr | ndcg@10 |
|---|---|---|---|---|
| hashing - model-cap512 | 0.145 [0.047, 0.337] | 0.164 [0.078, 0.361] | 0.061 [0.002, 0.104] | 0.088 [0.016, 0.142] |
| hashing - model-chunk512 | 0.049 [-0.093, 0.147] | 0.069 [-0.033, 0.265] | 0.027 [-0.013, 0.091] | 0.034 [-0.035, 0.077] |
| hashing - random | 0.196 [0.100, 0.359] | 0.285 [0.186, 0.498] | 0.137 [0.021, 0.167] | 0.113 [0.032, 0.145] |
| hashing - random-same-field | 0.197 [0.103, 0.359] | 0.288 [0.187, 0.508] | 0.137 [0.017, 0.167] | 0.113 [0.034, 0.145] |
| model-cap512 - hashing | -0.145 [-0.337, -0.047] | -0.164 [-0.361, -0.078] | -0.061 [-0.104, -0.002] | -0.088 [-0.142, -0.016] |
| model-cap512 - model-chunk512 | -0.097 [-0.237, -0.057] | -0.094 [-0.167, -0.048] | -0.034 [-0.043, -0.002] | -0.055 [-0.085, -0.023] |
| model-cap512 - random | 0.051 [-0.040, 0.126] | 0.121 [0.017, 0.241] | 0.077 [-0.002, 0.100] | 0.024 [-0.018, 0.049] |
| model-cap512 - random-same-field | 0.051 [-0.039, 0.132] | 0.125 [0.022, 0.250] | 0.076 [-0.005, 0.100] | 0.024 [-0.019, 0.049] |
| model-chunk512 - hashing | -0.049 [-0.147, 0.093] | -0.069 [-0.265, 0.033] | -0.027 [-0.091, 0.013] | -0.034 [-0.077, 0.035] |
| model-chunk512 - model-cap512 | 0.097 [0.057, 0.237] | 0.094 [0.048, 0.167] | 0.034 [0.002, 0.043] | 0.055 [0.023, 0.085] |
| model-chunk512 - random | 0.147 [0.073, 0.296] | 0.216 [0.091, 0.386] | 0.111 [0.006, 0.143] | 0.079 [0.022, 0.104] |
| model-chunk512 - random-same-field | 0.148 [0.071, 0.302] | 0.219 [0.095, 0.394] | 0.110 [0.003, 0.143] | 0.079 [0.020, 0.104] |

### hashing: per field (field of the query's primary topics)

| field | n | recall@10 | mrr |
|---|---|---|---|
| Biochemistry, Genetics and Molecular Biology | 72 | 0.235 [0.125, 0.414] | 0.175 [0.040, 0.204] |
| Chemistry | 1 | 0.000 [0.000, 0.000] | 0.125 [0.125, 0.125] |
| Computer Science | 3 | 0.333 [0.000, 0.500] | 0.366 [0.091, 0.503] |
| Medicine | 2 | 0.000 [0.000, 0.000] | 0.014 [0.007, 0.021] |
| Pharmacology, Toxicology and Pharmaceutics | 2 | 0.500 [0.000, 1.000] | 0.077 [0.012, 0.143] |
| Physics and Astronomy | 1 | 0.000 [0.000, 0.000] | 0.019 [0.019, 0.019] |

Recall@10 by positive kind: cross field positives: 0.095 [0.000, 0.375] (n=21); same field positives: 0.246 [0.146, 0.411] (n=70)
Diagnostics: top-10 equal to full re-rank top-10 in 0.654 of queries; list-length mismatches: 0.

### model-cap512: per field (field of the query's primary topics)

| field | n | recall@10 | mrr |
|---|---|---|---|
| Biochemistry, Genetics and Molecular Biology | 72 | 0.092 [0.000, 0.191] | 0.112 [0.021, 0.140] |
| Chemistry | 1 | 0.000 [0.000, 0.000] | 0.500 [0.500, 0.500] |
| Computer Science | 3 | 0.000 [0.000, 0.000] | 0.044 [0.038, 0.056] |
| Medicine | 2 | 0.000 [0.000, 0.000] | 0.114 [0.028, 0.200] |
| Pharmacology, Toxicology and Pharmaceutics | 2 | 0.250 [0.000, 0.500] | 0.057 [0.048, 0.067] |
| Physics and Astronomy | 1 | 0.000 [0.000, 0.000] | 0.005 [0.005, 0.005] |

Recall@10 by positive kind: cross field positives: 0.071 [0.000, 0.096] (n=21); same field positives: 0.093 [0.000, 0.215] (n=70)
Diagnostics: top-10 equal to full re-rank top-10 in 0.136 of queries; list-length mismatches: 0.

### model-chunk512: per field (field of the query's primary topics)

| field | n | recall@10 | mrr |
|---|---|---|---|
| Biochemistry, Genetics and Molecular Biology | 72 | 0.184 [0.091, 0.348] | 0.137 [0.024, 0.171] |
| Chemistry | 1 | 0.167 [0.167, 0.167] | 1.000 [1.000, 1.000] |
| Computer Science | 3 | 0.333 [0.000, 1.000] | 0.199 [0.174, 0.250] |
| Medicine | 2 | 0.000 [0.000, 0.000] | 0.091 [0.016, 0.167] |
| Pharmacology, Toxicology and Pharmaceutics | 2 | 0.250 [0.000, 0.500] | 0.101 [0.034, 0.167] |
| Physics and Astronomy | 1 | 0.000 [0.000, 0.000] | 0.004 [0.004, 0.004] |

Recall@10 by positive kind: cross field positives: 0.127 [0.039, 0.500] (n=21); same field positives: 0.176 [0.052, 0.311] (n=70)
Diagnostics: top-10 equal to full re-rank top-10 in 0.012 of queries; list-length mismatches: 0.

### random: per field (field of the query's primary topics)

| field | n | recall@10 | mrr |
|---|---|---|---|
| Biochemistry, Genetics and Molecular Biology | 72 | 0.037 [0.029, 0.047] | 0.036 [0.025, 0.039] |
| Chemistry | 1 | 0.033 [0.033, 0.033] | 0.058 [0.058, 0.058] |
| Computer Science | 3 | 0.075 [0.050, 0.087] | 0.039 [0.015, 0.050] |
| Medicine | 2 | 0.025 [0.000, 0.050] | 0.018 [0.016, 0.019] |
| Pharmacology, Toxicology and Pharmaceutics | 2 | 0.000 [0.000, 0.000] | 0.014 [0.008, 0.019] |
| Physics and Astronomy | 1 | 0.050 [0.050, 0.050] | 0.020 [0.020, 0.020] |

Recall@10 by positive kind: cross field positives: 0.034 [0.013, 0.039] (n=21); same field positives: 0.036 [0.030, 0.050] (n=70)

### random-same-field: per field (field of the query's primary topics)

| field | n | recall@10 | mrr |
|---|---|---|---|
| Biochemistry, Genetics and Molecular Biology | 72 | 0.040 [0.031, 0.051] | 0.038 [0.027, 0.041] |
| Chemistry | 1 | 0.025 [0.025, 0.025] | 0.053 [0.053, 0.053] |
| Computer Science | 3 | 0.000 [0.000, 0.000] | 0.017 [0.010, 0.020] |
| Medicine | 2 | 0.000 [0.000, 0.000] | 0.013 [0.012, 0.015] |
| Pharmacology, Toxicology and Pharmaceutics | 2 | 0.000 [0.000, 0.000] | 0.013 [0.008, 0.018] |
| Physics and Astronomy | 1 | 0.050 [0.050, 0.050] | 0.019 [0.019, 0.019] |

Recall@10 by positive kind: cross field positives: 0.004 [0.000, 0.019] (n=21); same field positives: 0.042 [0.033, 0.054] (n=70)

## Known collaborators (cold network: nobody connected yet)

- hashing: prior co-authors recall@10 0.535 [0.525, 1.000] (3 clusters: interval unreliable; naive per-query [0.503, 0.567], too narrow) (n=282); new co-authors when competing with them: recall@10 0.101 [0.101, 0.101] (1 cluster: interval unreliable; naive per-query [0.049, 0.160], too narrow), MRR 0.075 [0.075, 0.075] (1 cluster: interval unreliable; naive per-query [0.050, 0.111], too narrow) (n=81).
- model-cap512: prior co-authors recall@10 0.334 [0.326, 1.000] (3 clusters: interval unreliable; naive per-query [0.305, 0.364], too narrow) (n=282); new co-authors when competing with them: recall@10 0.050 [0.050, 0.050] (1 cluster: interval unreliable; naive per-query [0.014, 0.100], too narrow), MRR 0.069 [0.069, 0.069] (1 cluster: interval unreliable; naive per-query [0.039, 0.106], too narrow) (n=81).
- model-chunk512: prior co-authors recall@10 0.430 [0.000, 0.457] (3 clusters: interval unreliable; naive per-query [0.404, 0.460], too narrow) (n=282); new co-authors when competing with them: recall@10 0.135 [0.135, 0.135] (1 cluster: interval unreliable; naive per-query [0.072, 0.201], too narrow), MRR 0.092 [0.092, 0.092] (1 cluster: interval unreliable; naive per-query [0.059, 0.131], too narrow) (n=81).

## Limits

- Co-authorship is a proxy for 'these two should meet'. People who would benefit from meeting but never co-write are counted as misses, and some co-authorships come from shared labs or consortia rather than shared ideas.
- It cannot measure serendipitous cross-field matches, which are the product's point: those pairs rarely co-author within two years, so a system that finds them well can still score low here.
- Authors are represented by imported works only (empty profiles, default ranking weights, no learned weights, no blocks/goals/languages): profile text, outcomes and hard rules of real members are not exercised.
- Only co-authors inside the sampled pool can be positives; co-authors outside it are invisible (see n_out_of_pool_future_coauthor_keys). Results depend on the slice and on the pool size reported here.
- Histories: authors whose OpenAlex history could not be fetched completely (the builder's hard limit, or a count mismatch) are excluded as queries and as positives, so very prolific authors are under-represented. Without this exclusion a missing pre-cut-off work could hide a prior co-author and count a known collaborator as a first-time positive (see n_authors_excluded_incomplete_history).
- Selection: evaluated authors are chosen from works dated before the cut-off only, so the held-out window does not decide who is evaluated; the pool is still a dense slice of one or two topics.
- Intervals are a cluster bootstrap (queries linked by positive pairs are resampled together). It removes the double counting of each pair, but not the dependence from the one shared candidate pool, so intervals are still somewhat optimistic; with few clusters they are wide and unstable (n_clusters is reported).
- OpenAlex topic labels are assigned retrospectively by OpenAlex's own classifier; a small leakage through labels of pre-cut-off works cannot be ruled out.
- Design-partner ratings of real suggestions are still needed before calling matching good.
