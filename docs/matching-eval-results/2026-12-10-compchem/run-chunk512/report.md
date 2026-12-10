# Matching evaluation: held-out first-time co-authors

- Generated: 2026-12-10T02:59:19+00:00
- Dataset: OpenAlex primary topics Advanced Chemical Physics Studies, Advanced Physical and Chemical Molecular Interactions, Nonlinear Optical Crystals and Chromophores, Photolysis and Reactive Intermediates; authors chosen by works in 2016-2021 (before the cut-off 2022); top 300 by those works (source: openalex, built 2026-12-10T00:18:38+00:00)
- Split: fingerprints from works before 2022; positives = first co-authorship in 2022-2023 on works with at most 25 authors; prior co-authors excluded (treated as existing connections).
- Authors: 300 in the file; excluded for an incomplete OpenAlex history: 14 (history not recorded, kept: 0); candidates with a fingerprint: 286; queries scored: 93 (of 93); positive pairs: 162.
- **Candidate pool per query**: min 230, median 273, mean 269.44, max 283. Random recall@10 is about 10 / pool.
- Positives per query: min 1, median 1, mean 1.74, max 10; unreachable positives (no pre-cut-off work): 0; future co-author keys outside the pool: 7171.
- Intervals: 95% percentile, cluster bootstrap (queries linked by positive pairs resampled together); lo_query/hi_query in result.json are the naive per-query interval, comparison only; 1000 resamples, seed 7; 19 clusters over 93 queries.

## Systems

| system | kind | model | dim | status |
|---|---|---|---|---|
| random | baseline | - | - | ran |
| random-same-field | baseline | - | - | ran |
| hashing | production | hashing-stand-in | 256 | ran |
| model-chunk512 | production | nomic-ai/nomic-embed-text-v1.5 (512-token chunks, vectors averaged) | 256 | ran |

## Metrics (mean [95% cluster-bootstrap CI])

Production rows: recall@10 and nDCG@10 come from `suggestions(limit=10)`, recall@20 from `limit=20`, MRR from the full re-ranked list.

| system | recall@10 | recall@20 | mrr | ndcg@10 |
|---|---|---|---|---|
| random | 0.041 [0.034, 0.049] | 0.079 [0.066, 0.088] | 0.037 [0.027, 0.042] | 0.022 [0.016, 0.025] |
| random-same-field | 0.058 [0.033, 0.085] | 0.105 [0.067, 0.154] | 0.048 [0.031, 0.061] | 0.031 [0.017, 0.044] |
| hashing | 0.238 [0.108, 0.375] | 0.355 [0.222, 0.509] | 0.188 [0.076, 0.278] | 0.167 [0.066, 0.276] |
| model-chunk512 | 0.182 [0.067, 0.260] | 0.282 [0.135, 0.373] | 0.127 [0.048, 0.169] | 0.112 [0.034, 0.161] |

Naive per-query interval for recall@10 (treats queries as independent; comparison only, too narrow): random [0.033, 0.048]; random-same-field [0.043, 0.074]; hashing [0.170, 0.321]; model-chunk512 [0.117, 0.258]

## Paired differences (same queries)

| system | recall@10 | recall@20 | mrr | ndcg@10 |
|---|---|---|---|---|
| hashing - model-chunk512 | 0.056 [-0.006, 0.155] | 0.073 [-0.003, 0.200] | 0.061 [-0.007, 0.159] | 0.055 [-0.000, 0.139] |
| hashing - random | 0.198 [0.068, 0.333] | 0.276 [0.147, 0.431] | 0.151 [0.048, 0.243] | 0.145 [0.048, 0.254] |
| hashing - random-same-field | 0.181 [0.059, 0.317] | 0.250 [0.124, 0.400] | 0.140 [0.043, 0.234] | 0.136 [0.043, 0.246] |
| model-chunk512 - hashing | -0.056 [-0.155, 0.006] | -0.073 [-0.200, 0.003] | -0.061 [-0.159, 0.007] | -0.055 [-0.139, 0.000] |
| model-chunk512 - random | 0.141 [0.025, 0.221] | 0.203 [0.060, 0.293] | 0.090 [0.019, 0.130] | 0.091 [0.015, 0.140] |
| model-chunk512 - random-same-field | 0.124 [0.012, 0.197] | 0.177 [0.029, 0.265] | 0.079 [0.011, 0.119] | 0.081 [0.011, 0.127] |

### random: per field (field of the query's primary topics)

| field | n | recall@10 | mrr |
|---|---|---|---|
| Agricultural and Biological Sciences | 2 | 0.075 [0.050, 0.100] | 0.036 [0.029, 0.044] |
| Biochemistry, Genetics and Molecular Biology | 1 | 0.025 [0.025, 0.025] | 0.023 [0.023, 0.023] |
| Chemistry | 12 | 0.035 [0.021, 0.057] | 0.035 [0.021, 0.050] |
| Energy | 1 | 0.000 [0.000, 0.000] | 0.012 [0.012, 0.012] |
| Materials Science | 11 | 0.050 [0.033, 0.065] | 0.037 [0.013, 0.047] |
| Pharmacology, Toxicology and Pharmaceutics | 1 | 0.000 [0.000, 0.000] | 0.012 [0.012, 0.012] |
| Physics and Astronomy | 65 | 0.040 [0.028, 0.051] | 0.038 [0.026, 0.043] |

Recall@10 by positive kind: same field positives: 0.041 [0.031, 0.052] (n=65); cross field positives: 0.039 [0.032, 0.047] (n=40)

### random-same-field: per field (field of the query's primary topics)

| field | n | recall@10 | mrr |
|---|---|---|---|
| Agricultural and Biological Sciences | 2 | 0.075 [0.050, 0.100] | 0.030 [0.027, 0.034] |
| Biochemistry, Genetics and Molecular Biology | 1 | 0.025 [0.025, 0.025] | 0.021 [0.021, 0.021] |
| Chemistry | 12 | 0.013 [0.000, 0.032] | 0.024 [0.008, 0.049] |
| Energy | 1 | 0.000 [0.000, 0.000] | 0.011 [0.011, 0.011] |
| Materials Science | 11 | 0.164 [0.000, 0.321] | 0.094 [0.011, 0.181] |
| Pharmacology, Toxicology and Pharmaceutics | 1 | 0.000 [0.000, 0.000] | 0.012 [0.012, 0.012] |
| Physics and Astronomy | 65 | 0.050 [0.029, 0.060] | 0.047 [0.027, 0.056] |

Recall@10 by positive kind: same field positives: 0.096 [0.060, 0.164] (n=65); cross field positives: 0.004 [0.000, 0.011] (n=40)

### hashing: per field (field of the query's primary topics)

| field | n | recall@10 | mrr |
|---|---|---|---|
| Agricultural and Biological Sciences | 2 | 0.250 [0.000, 0.500] | 0.150 [0.100, 0.200] |
| Biochemistry, Genetics and Molecular Biology | 1 | 1.000 [1.000, 1.000] | 1.000 [1.000, 1.000] |
| Chemistry | 12 | 0.188 [0.019, 0.333] | 0.161 [0.040, 0.312] |
| Energy | 1 | 0.000 [0.000, 0.000] | 0.034 [0.034, 0.034] |
| Materials Science | 11 | 0.326 [0.000, 0.554] | 0.213 [0.052, 0.399] |
| Pharmacology, Toxicology and Pharmaceutics | 1 | 1.000 [1.000, 1.000] | 0.500 [0.500, 0.500] |
| Physics and Astronomy | 65 | 0.213 [0.064, 0.341] | 0.175 [0.052, 0.267] |

Recall@10 by positive kind: same field positives: 0.273 [0.147, 0.417] (n=65); cross field positives: 0.219 [0.068, 0.365] (n=40)
Diagnostics: top-10 equal to full re-rank top-10 in 0.645 of queries; list-length mismatches: 0.

### model-chunk512: per field (field of the query's primary topics)

| field | n | recall@10 | mrr |
|---|---|---|---|
| Agricultural and Biological Sciences | 2 | 0.250 [0.000, 0.500] | 0.155 [0.143, 0.167] |
| Biochemistry, Genetics and Molecular Biology | 1 | 0.000 [0.000, 0.000] | 0.500 [0.500, 0.500] |
| Chemistry | 12 | 0.104 [0.000, 0.292] | 0.183 [0.059, 0.354] |
| Energy | 1 | 0.000 [0.000, 0.000] | 0.024 [0.024, 0.024] |
| Materials Science | 11 | 0.152 [0.000, 0.357] | 0.091 [0.017, 0.180] |
| Pharmacology, Toxicology and Pharmaceutics | 1 | 0.000 [0.000, 0.000] | 0.028 [0.028, 0.028] |
| Physics and Astronomy | 65 | 0.208 [0.059, 0.315] | 0.119 [0.024, 0.174] |

Recall@10 by positive kind: same field positives: 0.239 [0.103, 0.346] (n=65); cross field positives: 0.106 [0.000, 0.262] (n=40)
Diagnostics: top-10 equal to full re-rank top-10 in 0.021 of queries; list-length mismatches: 0.

## Known collaborators (cold network: nobody connected yet)

- hashing: prior co-authors recall@10 0.445 [0.441, 1.000] (2 clusters: interval unreliable; naive per-query [0.411, 0.479], too narrow) (n=281); new co-authors when competing with them: recall@10 0.189 [0.189, 0.189] (1 cluster: interval unreliable; naive per-query [0.121, 0.266], too narrow), MRR 0.088 [0.088, 0.088] (1 cluster: interval unreliable; naive per-query [0.059, 0.124], too narrow) (n=93).
- model-chunk512: prior co-authors recall@10 0.397 [0.393, 1.000] (2 clusters: interval unreliable; naive per-query [0.365, 0.429], too narrow) (n=281); new co-authors when competing with them: recall@10 0.117 [0.117, 0.117] (1 cluster: interval unreliable; naive per-query [0.065, 0.177], too narrow), MRR 0.081 [0.081, 0.081] (1 cluster: interval unreliable; naive per-query [0.053, 0.113], too narrow) (n=93).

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
