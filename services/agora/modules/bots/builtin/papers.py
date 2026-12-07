"""Adapter over integrations.api.new_arxiv_papers (lazy; degrades to no papers)."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from .base import clip


def fetch_papers(db: Session, keywords: list[str], categories: list[str], since: datetime) -> list[dict[str, Any]]:
    try:
        from agora.modules.integrations.api import new_arxiv_papers
    except ImportError:
        return []
    try:
        raw = new_arxiv_papers(db, keywords=keywords, categories=categories, since=since)
    except TypeError:
        raw = new_arxiv_papers(db, keywords, since)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for p in raw or []:
        pid = str(p.get("id") or p.get("arxiv_id") or p.get("url") or p.get("title") or "")
        if not pid:
            continue
        url = p.get("url") or p.get("link") or (f"https://arxiv.org/abs/{pid}" if "/" not in pid or pid.count("/") == 1 else "")
        out.append({"id": pid, "title": clip(str(p.get("title", "")), 200), "url": url,
                    "summary": clip(str(p.get("summary") or p.get("abstract") or ""), 280)})
    return out


def render(p: dict[str, Any]) -> str:
    # Paper text is untrusted; it is only ever posted as plain chat text, truncated, never fed to an LLM.
    line = f"**{p['title']}**"
    if p.get("url"):
        line += f" {p['url']}"
    if p.get("summary"):
        line += f"\n> {p['summary']}"
    return line
