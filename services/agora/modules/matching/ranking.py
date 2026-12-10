"""Pair features, scoring, the "why you match" line, hard rules, and the outcome learner.

Score (all features in [0, 1]):

    score = w.sim * sim
          + w.cross * sim * cross        # cross-field boost: only pays when the work is similar
          + w.methods * shared_methods + w.topics * shared_topics
          + w.coauthors * shared_coauthors + w.complement * complement

Learner (deterministic, documented in README): each outcome has a label weight
(save +1, request_sent +1, request_accepted +2, fit_good +3, skip -1, fit_bad -3). For each feature f,
    w_f = default_f * clip(1 + LR * sum(label * (x_f - mean_f)) / sum(|label|), MIN_MULT, MAX_MULT)
so features that are higher on positive outcomes than on average gain weight, and vice versa.
Until MIN_OUTCOMES outcomes exist the defaults are used.

`sim` is the cosine CALIBRATED to the embedder: (cosine - floor) / (1 - floor), clipped to [0, 1], where the floor
is the cosine of two unrelated texts for that model (`similarity_floor` on the embedder; 0 for the word-overlap
stand-in, whose unrelated texts score about 0). Without it a model whose unrelated texts already score 0.6 lets the
fixed bonuses (cross-field, shared methods/topics) outweigh real similarity: found on the test server 2026-12-10,
a same-field near-twin (cosine 0.93) ranked below twenty cross-field strangers.
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core.db import cosine
from agora.core.embeddings import tokenize

from .models import Fingerprint, Outcome, Weights

FEATURES = ("sim", "cross", "methods", "topics", "coauthors", "complement")
DEFAULT_WEIGHTS: dict[str, float] = {
    "sim": 1.0,
    "cross": 0.6,
    "methods": 0.35,
    "topics": 0.15,
    "coauthors": 0.2,
    "complement": 0.2,
}
LABELS: dict[str, float] = {
    "save": 1.0,
    "request_sent": 1.0,
    "request_accepted": 2.0,
    "fit_good": 3.0,
    "skip": -1.0,
    "fit_bad": -3.0,
}
LR = 1.0
MIN_MULT, MAX_MULT = 0.25, 3.0
MIN_OUTCOMES = 20
RETRAIN_EVERY = 10

# Goals are what a person is looking for. Mentor-seekers fit mentee-seekers (people offering mentorship).
GOAL_COMPLEMENT: dict[str, set[str]] = {"mentor": {"mentee"}, "mentee": {"mentor"}}


def _jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _cap(n: int, top: int) -> float:
    return min(n, top) / top


def cross_field(a: Fingerprint, b: Fingerprint) -> float:
    """1 when both have field labels and none are shared; 0 when unknown or identical."""
    fa, fb = set(a.fields or []), set(b.fields or [])
    if not fa or not fb:
        return 0.0
    return 1.0 - _jaccard(fa, fb)


def complement_items(viewer: Fingerprint, other: Fingerprint) -> list[str]:
    """The other person's methods that the viewer mentions in their open questions."""
    needs = set(viewer.needs or [])
    return [m for m in (other.methods or []) if needs & set(m.split()) and m not in (viewer.methods or [])]


# Evaluation override for the similarity floor (None: the active embedder's own `similarity_floor`).
SIM_FLOOR: float | None = None


def sim_floor() -> float:
    if SIM_FLOOR is not None:
        return SIM_FLOOR
    from agora.core.embeddings import get_embedder

    return float(getattr(get_embedder(), "similarity_floor", 0.0) or 0.0)


def calibrate(sim: float, floor: float) -> float:
    if floor <= 0.0:
        return max(0.0, float(sim))
    return min(1.0, max(0.0, (float(sim) - floor) / (1.0 - floor)))


def features(viewer: Fingerprint, other: Fingerprint, sim: float | None = None) -> dict:
    if sim is None:
        sim = cosine(viewer.vector, other.vector) if viewer.vector and other.vector else 0.0
    shared_m = sorted(set(viewer.methods or []) & set(other.methods or []))
    shared_t = sorted(set(viewer.topics or []) & set(other.topics or []))
    shared_c = set(viewer.coauthors or []) & set(other.coauthors or [])
    comp = complement_items(viewer, other)
    return {
        "sim": calibrate(float(sim), sim_floor()),
        "cross": cross_field(viewer, other),
        "methods": _cap(len(shared_m), 3),
        "topics": _cap(len(shared_t), 3),
        "coauthors": _cap(len(shared_c), 3),
        "complement": _cap(len(comp), 2),
        "_shared_methods": shared_m,
        "_shared_topics": shared_t,
        "_n_coauthors": len(shared_c),
        "_complement": comp,
    }


def score(feats: dict, w: dict[str, float]) -> float:
    return (
        w["sim"] * feats["sim"]
        + w["cross"] * feats["sim"] * feats["cross"]
        + w["methods"] * feats["methods"]
        + w["topics"] * feats["topics"]
        + w["coauthors"] * feats["coauthors"]
        + w["complement"] * feats["complement"]
    )


def public_features(feats: dict) -> dict:
    return {k: round(float(feats[k]), 4) for k in FEATURES}


def _list(items: list[str], n: int = 2) -> str:
    items = items[:n]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _norm(x: object) -> str:
    return " ".join(str(x).lower().split())


def visible_terms(visible: dict | None) -> dict[str, set[str]]:
    """What the viewer may see of the other person, normalised: methods, topics, fields and word tokens of every
    visible value. `None` (unknown) is treated as nothing visible: explanations fail closed (audit N4)."""
    v = visible or {}
    out = {k: {_norm(x) for x in (v.get(k) or []) if isinstance(v.get(k), list)} for k in ("methods", "topics", "fields")}
    words: set[str] = set()
    for key, val in v.items():
        if key in ("user_id", "display_name", "links", "visibility", "agent_shareable"):
            continue
        words |= set(tokenize(" ".join(map(str, val)) if isinstance(val, list) else str(val or "")))
    out["tokens"] = words
    return out


def shown_features(feats: dict, visible: dict | None) -> dict:
    """The parts of `feats` that may be named to the viewer: shared methods/topics/complement the other person shows."""
    t = visible_terms(visible)
    return {"methods": [m for m in feats["_shared_methods"] if m in t["methods"]],
            "topics": [x for x in feats["_shared_topics"] if x in t["topics"]],
            "complement": [m for m in feats["_complement"] if m in t["methods"]]}


def why_line(viewer: Fingerprint, other: Fingerprint, feats: dict, visible: dict | None) -> str:
    """One line built only from stored data the viewer may see. `visible` is the other's profile as the viewer may
    see it (profile.api.visible_profile); None names nothing of theirs (fail closed)."""
    t = visible_terms(visible)
    shown = shown_features(feats, visible)
    methods, topics, comp = shown["methods"], shown["topics"], shown["complement"]
    other_fields = [f for f in (other.fields or []) if f in t["fields"]]
    parts: list[str] = []
    if methods:
        parts.append(f"You both use {_list(methods)}")
    # The count comes from imported works, which no profile field governs: name it only to a viewer who may see
    # something of this person (fail closed like methods/topics/fields; audit N4). The score keeps the feature.
    if feats["_n_coauthors"] and any(t.values()):
        n = feats["_n_coauthors"]
        parts.append(f"you share {n} co-author{'s' if n > 1 else ''}")
    if topics and len(parts) < 2:
        parts.append(f"overlapping topics: {_list(topics)}")
    if comp and len(parts) < 2:
        parts.append(f"they work with {_list(comp)}, which you asked about")
    if feats["cross"] >= 0.99 and viewer.fields and other_fields and len(parts) < 2:
        parts.append(f"a bridge between {viewer.fields[0]} and {other_fields[0]}")
    if not parts:
        shared_kw = [k for k in (viewer.keywords or []) if k in set(other.keywords or []) and k in t["tokens"]]
        if shared_kw:
            parts.append(f"Similar research language: {_list(shared_kw, 3)}")
        else:
            parts.append("Similar research profile")
    line = "; ".join(parts)
    return line[0].upper() + line[1:]


# ---------------------------------------------------------------- hard rules


def goals_compatible(a: list[str], b: list[str]) -> bool:
    if not a or not b:
        return True
    return any(gb in GOAL_COMPLEMENT.get(ga, {ga}) for ga in a for gb in b)


def languages_compatible(a: list[str], b: list[str]) -> bool:
    return not a or not b or bool(set(a) & set(b))


def pair_allowed(viewer: Fingerprint, other: Fingerprint) -> bool:
    return goals_compatible(viewer.goals or [], other.goals or []) and languages_compatible(
        viewer.languages or [], other.languages or []
    )


# ---------------------------------------------------------------- learner


def get_weights(db: Session) -> dict[str, float]:
    row = db.execute(select(Weights).where(Weights.key == "global")).scalar_one_or_none()
    w = dict(DEFAULT_WEIGHTS)
    if row is not None:
        w.update({k: float(v) for k, v in (row.weights or {}).items() if k in DEFAULT_WEIGHTS})
    return w


def learn_weights(outcomes: list[tuple[str, dict]]) -> dict[str, float]:
    """Pure function: (kind, features) pairs -> weights. See module docstring."""
    labelled = [(LABELS[k], f) for k, f in outcomes if k in LABELS and f]
    if len(labelled) < MIN_OUTCOMES:
        return dict(DEFAULT_WEIGHTS)
    total = sum(abs(lab) for lab, _ in labelled)
    out: dict[str, float] = {}
    for name in FEATURES:
        mean = sum(float(f.get(name, 0.0)) for _, f in labelled) / len(labelled)
        signal = sum(lab * (float(f.get(name, 0.0)) - mean) for lab, f in labelled) / total
        mult = min(MAX_MULT, max(MIN_MULT, 1.0 + LR * signal))
        out[name] = round(DEFAULT_WEIGHTS[name] * mult, 6)
    return out


def retrain(db: Session) -> dict[str, float]:
    rows = db.execute(select(Outcome.kind, Outcome.features).order_by(Outcome.created_at, Outcome.id)).all()
    w = learn_weights([(k, f) for k, f in rows])
    row = db.execute(select(Weights).where(Weights.key == "global")).scalar_one_or_none()
    if row is None:
        row = Weights(key="global")
        db.add(row)
    row.weights = w
    row.n_outcomes = len(rows)
    db.flush()
    return w


def maybe_retrain(db: Session) -> None:
    n = db.execute(select(func.count(Outcome.id))).scalar_one()
    if n >= MIN_OUTCOMES and n % RETRAIN_EVERY == 0:
        retrain(db)
