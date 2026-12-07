"""Local deterministic referee model: answers "do the two materials overlap?" questions, nothing else.

Standard library only, so the same file runs inside the sealed Neutral Ground container (python:3.12-alpine, no
agora package, no network) via `python -I -c <this source> <questions> <params> <in_a> <in_b> <out>`, and in
process (`answer()`, with `agora.core.embeddings` vectors). It reads both secrets, writes ONE file `answer.json`
({question_id: "yes"|"no"|"cannot_say"}) and nothing else; the referee control plane validates it strictly.

The vectors are the same feature hashing as `agora.core.embeddings.HashingEmbedder` (tested for equality).
Rules: a question that is not about overlap/similarity gets "cannot_say". For overlap questions the cosine of
the two materials' vectors decides: >= yes threshold -> "yes", < no threshold -> "no", in between or either side
too short -> "cannot_say". Words like "identical"/"same"/"duplicate" use the strict thresholds. It cannot be
talked into an answer by instructions planted in the material, but a side can pad its material with the other's
likely vocabulary to push similarity up: a strong hint, not proof.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import re
import sys
from collections.abc import Callable

_TOKEN = re.compile(r"[a-z0-9][a-z0-9\-\+]*")
_STOP = frozenset(
    ["a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have", "i", "in", "is", "it", "its",
     "of", "on", "or", "that", "the", "this", "to", "was", "we", "with", "our", "my", "using", "use", "used",
     "study", "studies", "research", "work", "working"]
)
OVERLAP = re.compile(r"\b(overlap\w*|similar\w*|same|match\w*|shared?|common|duplicat\w*|identical|cover\w*|"
                     r"coincide\w*|resembl\w*|related|alike)\b", re.IGNORECASE)
STRICT = re.compile(r"\b(identical|same|duplicat\w*)\b", re.IGNORECASE)
DEFAULTS = {"dim": 256, "yes": 0.30, "no": 0.10, "strict_yes": 0.95, "strict_no": 0.70, "min_tokens": 5,
            "max_chars": 200_000}

Embed = Callable[[list[str]], list[list[float]]]


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP and len(t) > 1]


def hashing_embed(texts: list[str], dim: int = 256) -> list[list[float]]:
    out = []
    for text in texts:
        vec = [0.0] * dim
        toks = tokenize(text)
        for f in toks + [f"{a}_{b}" for a, b in itertools.pairwise(toks)]:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
            vec[h % dim] += 1.0 if (h >> 63) & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in vec))
        out.append([x / norm for x in vec] if norm else vec)
    return out


def cosine(a: list[float], b: list[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=False)) / (na * nb) if na and nb else 0.0


def answer(questions: list[dict], secret_a: str, secret_b: str, params: dict | None = None,
           embed: Embed | None = None) -> dict[str, str]:
    p = {**DEFAULTS, **(params or {})}
    a, b = secret_a[: int(p["max_chars"])], secret_b[: int(p["max_chars"])]
    enough = min(len(tokenize(a)), len(tokenize(b))) >= int(p["min_tokens"])
    sim = 0.0
    if enough:
        va, vb = (embed or (lambda t: hashing_embed(t, int(p["dim"]))))([a, b])
        sim = cosine(va, vb)
    out: dict[str, str] = {}
    for q in questions:
        text = str(q.get("text", ""))
        if not enough or not OVERLAP.search(text):
            out[str(q["id"])] = "cannot_say"
            continue
        yes, no = (p["strict_yes"], p["strict_no"]) if STRICT.search(text) else (p["yes"], p["no"])
        out[str(q["id"])] = "yes" if sim >= yes else "no" if sim < no else "cannot_say"
    return out


def main(argv: list[str]) -> int:
    questions, params = json.loads(argv[0]), json.loads(argv[1])
    in_a, in_b, out_dir = argv[2], argv[3], argv[4]
    with open(os.path.join(in_a, "secret.txt"), encoding="utf-8", errors="replace") as fa:
        secret_a = fa.read()
    with open(os.path.join(in_b, "secret.txt"), encoding="utf-8", errors="replace") as fb:
        secret_b = fb.read()
    result = answer(questions, secret_a, secret_b, params)
    with open(os.path.join(out_dir, "answer.json"), "w", encoding="utf-8") as fo:
        fo.write(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
