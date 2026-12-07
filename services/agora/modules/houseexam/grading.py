"""Pure grading and statistics: deterministic graders, bootstrap confidence intervals, switch decision."""
from __future__ import annotations

import random
import re
from collections.abc import Callable, Sequence

_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def norm(text: str) -> str:
    return " ".join(text.strip().lower().split()).strip(".")


def grade_exact(output: str, reference: str) -> float:
    return 1.0 if norm(output) == norm(reference) else 0.0


def grade_numeric(output: str, reference: str, tolerance: float = 0.0, relative: bool = False) -> float:
    m = _NUM.findall(output.replace(",", ""))
    if not m:
        return 0.0
    got, want = float(m[-1]), float(reference)
    allowed = abs(want) * tolerance if relative else tolerance
    return 1.0 if abs(got - want) <= allowed + 1e-12 else 0.0


def parse_judge(text: str) -> float:
    """Judge must answer `SCORE: <0..1>`; anything else counts as 0 (fail closed)."""
    m = re.search(r"SCORE:\s*([01](?:\.\d+)?)", text)
    if not m:
        return 0.0
    return max(0.0, min(1.0, float(m.group(1))))


def grade(item: dict, output: str, judge: Callable[[dict, str], float] | None = None) -> tuple[float, str]:
    kind = item.get("kind")
    if kind == "exact":
        return grade_exact(output, str(item["reference"])), "exact"
    if kind == "numeric":
        return grade_numeric(output, str(item["reference"]), float(item.get("tolerance") or 0),
                             bool(item.get("relative"))), "numeric"
    if judge is None:
        return 0.0, "ungraded"
    return judge(item, output), "judge"


def bootstrap_ci(scores: Sequence[float], n: int = 1000, alpha: float = 0.05, seed: int = 7) -> tuple[float, float, float]:
    if not scores:
        return 0.0, 0.0, 0.0
    rng = random.Random(seed)
    k = len(scores)
    means = sorted(sum(rng.choice(scores) for _ in range(k)) / k for _ in range(n))
    lo, hi = means[int(alpha / 2 * n)], means[min(n - 1, int((1 - alpha / 2) * n))]
    return sum(scores) / k, lo, hi


def paired_diff_ci(a: dict[str, float], b: dict[str, float], n: int = 1000, seed: int = 11) -> tuple[float, float, float]:
    common = sorted(set(a) & set(b))
    diffs = [b[i] - a[i] for i in common]
    return bootstrap_ci(diffs, n=n, seed=seed)


def decide(current: dict[str, float], candidate: dict[str, float], min_items: int = 5) -> dict:
    """switch / do_not_switch / inconclusive from paired per-item scores (item_id -> score)."""
    common = sorted(set(current) & set(candidate))
    mean, lo, hi = paired_diff_ci(current, candidate)
    if len(common) < min_items:
        verdict = "inconclusive"
    elif lo > 0:
        verdict = "switch"
    elif hi < 0:
        verdict = "do_not_switch"
    else:
        verdict = "inconclusive"
    changed = [{"item_id": i, "current": current[i], "candidate": candidate[i]}
               for i in common if (current[i] >= 0.5) != (candidate[i] >= 0.5)]
    return {"verdict": verdict, "mean_diff": mean, "ci": [lo, hi], "items_compared": len(common), "changed": changed}
