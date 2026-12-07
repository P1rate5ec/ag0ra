"""Extract linked code and data (GitHub, Zenodo, OSF, Hugging Face) from text."""
from __future__ import annotations

import re

_URL = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
_ZENODO_DOI = re.compile(r"\b10\.5281/zenodo\.(\d+)\b", re.IGNORECASE)
_TRAIL = ".,;:!?)]}'\""


def _classify(url: str) -> tuple[str, str] | None:
    m = re.match(r"^https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)", url, re.IGNORECASE)
    if m:
        repo = re.sub(r"\.git$", "", m.group(2))
        return "code", f"https://github.com/{m.group(1)}/{repo}"
    m = re.match(r"^https?://(?:www\.)?zenodo\.org/(?:records?|deposit)/(\d+)", url, re.IGNORECASE)
    if m:
        return "data", f"https://zenodo.org/records/{m.group(1)}"
    m = re.match(r"^https?://(?:www\.)?osf\.io/([a-z0-9]{4,8})\b", url, re.IGNORECASE)
    if m:
        return "data", f"https://osf.io/{m.group(1).lower()}"
    m = re.match(r"^https?://(?:www\.)?huggingface\.co/(datasets/|spaces/)?([\w.-]+)/([\w.-]+)", url, re.IGNORECASE)
    if m and m.group(2).lower() not in {"docs", "blog", "models", "papers"}:
        prefix = m.group(1) or ""
        kind = "data" if prefix == "datasets/" else "code"
        return kind, f"https://huggingface.co/{prefix}{m.group(2)}/{m.group(3)}"
    return None


def extract_links(*texts: str) -> list[dict[str, str]]:
    """Returns [{"kind": "code"|"data", "url": ...}] de-duplicated, order preserved."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(kind: str, url: str) -> None:
        if url.lower() not in seen:
            seen.add(url.lower())
            out.append({"kind": kind, "url": url})

    for text in texts:
        if not text:
            continue
        for raw in _URL.findall(text):
            hit = _classify(raw.rstrip(_TRAIL))
            if hit:
                add(*hit)
        for m in _ZENODO_DOI.finditer(text):
            add("data", f"https://zenodo.org/records/{m.group(1)}")
    return out
