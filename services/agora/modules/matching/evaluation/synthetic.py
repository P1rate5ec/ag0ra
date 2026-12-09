"""Deterministic synthetic dataset: checks that the harness runs and catches leakage. It says NOTHING about match
quality: the texts are made-up words, and same-topic people share words by construction, so any word-overlap
model "wins" here. Never quote these numbers as evidence.

How it is generated (all from `random.Random(seed)`, so the same seed gives byte-identical JSON):
- `n_fields` fields, each with `topics_per_field` topics. Every field and topic gets a vocabulary of made-up words.
- `authors_per_topic` authors per topic, paired into labs of two that co-write before the cut-off (prior
  co-authors). About a third of authors also have a secondary topic in another field.
- Each author writes 2-5 works before the cut-off (text: 50% topic words, 20% field words, 30% shared words).
- In [cutoff, cutoff + 2) each author starts one new collaboration: mostly with someone from the same topic outside
  the lab, otherwise with someone in their secondary topic (a cross-field positive). Some new works carry a token
  `postcutoffleak` so tests can prove post-cut-off text never reaches a fingerprint.
- Authors with an even index are keyed by a fake ORCID in `coauthor_keys` (like the OpenAlex client does).
"""
from __future__ import annotations

import random
from typing import Any

from .dataset import Dataset, dataset_from_dict

LEAK_TOKEN = "postcutoffleak"
_SYL = ["ka", "lo", "mi", "ne", "ru", "sa", "to", "vi", "ze", "qu", "dra", "fen", "gol", "hix", "jup", "wex"]


def _word(rng: random.Random) -> str:
    return "".join(rng.choice(_SYL) for _ in range(3))


def _vocab(rng: random.Random, n: int, taken: set[str]) -> list[str]:
    out: list[str] = []
    while len(out) < n:
        w = _word(rng)
        if w not in taken:
            taken.add(w)
            out.append(w)
    return out


def build_synthetic(seed: int = 7, n_fields: int = 4, topics_per_field: int = 3, authors_per_topic: int = 6,
                    cutoff: int = 2020, first_year: int = 2014) -> Dataset:
    rng = random.Random(seed)
    taken: set[str] = set()
    generic = _vocab(rng, 60, taken)
    fields = [f"Synthetic Field {i}" for i in range(n_fields)]
    field_vocab = {f: _vocab(rng, 20, taken) for f in fields}
    topics = [(f, f"{f} topic {j}") for f in fields for j in range(topics_per_field)]
    topic_vocab = {t: _vocab(rng, 30, taken) for _, t in topics}

    authors: list[dict[str, Any]] = []
    for ti, (f, t) in enumerate(topics):
        for j in range(authors_per_topic):
            n = len(authors)
            aid = f"S{n:04d}"
            orcid = f"0000-0000-0000-{n:04d}" if n % 2 == 0 else None
            authors.append({"id": aid, "key": orcid or aid, "keys": [aid] + ([orcid] if orcid else []),
                            "field": f, "topic": t, "topic_index": ti, "lab": j // 2, "second": None, "works": []})
    for a in authors:
        if rng.random() < 0.33:
            others = [t for f, t in topics if f != a["field"]]
            a["second"] = rng.choice(others)
    field_of = {t: f for f, t in topics}

    def text(topic: str, n: int) -> str:
        f = field_of[topic]
        words = [rng.choice(topic_vocab[topic]) if (r := rng.random()) < 0.5
                 else rng.choice(field_vocab[f]) if r < 0.7 else rng.choice(generic) for _ in range(n)]
        return " ".join(words)

    work_n = 0

    def add_work(members: list[dict[str, Any]], topic: str, year: int, leak: bool = False) -> None:
        nonlocal work_n
        work_n += 1
        abstract = text(topic, 40) + (f" {LEAK_TOKEN}" if leak else "")
        w = {"id": f"W{work_n:05d}", "doi": f"10.0000/synthetic.{work_n}", "title": text(topic, 7).capitalize(),
             "abstract": abstract, "year": year, "topics": [{"name": topic, "field": field_of[topic]}],
             "coauthor_keys": [m["key"] for m in members]}
        for m in members:
            m["works"].append(dict(w))

    by_topic: dict[str, list[dict[str, Any]]] = {}
    for a in authors:
        by_topic.setdefault(a["topic"], []).append(a)
    for a in authors:  # before the cut-off: solo work and lab work
        for _ in range(rng.randint(2, 5)):
            lab = [b for b in by_topic[a["topic"]] if b["lab"] == a["lab"] and b is not a]
            members = [a, *lab[:1]] if lab and rng.random() < 0.6 else [a]
            topic = a["second"] if a["second"] and rng.random() < 0.3 else a["topic"]
            add_work(members, topic, rng.randint(first_year, cutoff - 1))
    for a in authors:  # after the cut-off: one new collaboration each
        if a["second"] and rng.random() < 0.4:
            pool, topic = by_topic[a["second"]], a["second"]
        else:
            pool = [b for b in by_topic[a["topic"]] if b["lab"] != a["lab"]]
            topic = a["topic"]
        if pool:
            add_work([a, rng.choice(pool)], topic, rng.randint(cutoff, cutoff + 1), leak=rng.random() < 0.5)
    raw = {"meta": {"synthetic": True, "source": "synthetic", "seed": seed, "cutoff_hint": cutoff,
                    "slice": f"synthetic: {n_fields} fields x {topics_per_field} topics x {authors_per_topic} authors"},
           "authors": [{"id": a["id"], "keys": a["keys"], "works": a["works"]} for a in authors]}
    return dataset_from_dict(raw)
