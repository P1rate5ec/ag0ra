from __future__ import annotations

from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator

Level = Literal["public", "followers", "matches", "private"]
SHORT = Field(default=None, max_length=80)


def _clean_list(v: list[str] | None, limit: int = 30, maxlen: int = 120) -> list[str] | None:
    if v is None:
        return None
    out: list[str] = []
    for item in v:
        item = " ".join(str(item).split())[:maxlen]
        if item and item.lower() not in {o.lower() for o in out}:
            out.append(item)
    return out[:limit]


class ProfileIn(BaseModel):
    """All optional: PATCH and onboarding steps send only what changed."""

    display_name: str | None = Field(default=None, max_length=200)
    bio: str | None = Field(default=None, max_length=3000)
    fields: list[str] | None = None
    methods: list[str] | None = None
    topics: list[str] | None = None
    career_stage: str | None = Field(default=None, max_length=32)
    goals: list[str] | None = None
    languages: list[str] | None = None
    timezone: str | None = Field(default=None, max_length=64)
    open_questions: list[str] | None = None
    availability: str | None = Field(default=None, max_length=500)
    links: dict[str, str] | None = None
    visibility: dict[str, Level] | None = None
    agent_shareable: dict[str, bool] | None = None

    @field_validator("fields", "methods", "topics", "goals", "languages")
    @classmethod
    def _lists(cls, v):
        return _clean_list(v)

    @field_validator("open_questions")
    @classmethod
    def _questions(cls, v):
        return _clean_list(v, limit=10, maxlen=500)

    @field_validator("links")
    @classmethod
    def _links(cls, v):
        if v is None:
            return None
        allowed = {"scholar", "github", "website", "orcid", "linkedin", "other"}
        out: dict[str, str] = {}
        for key, url in v.items():
            if key not in allowed:
                raise ValueError(f"unknown link type {key}")
            url = url.strip()
            if not url:
                continue
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError(f"{key}: must be an http(s) URL")
            host = parsed.netloc.lower()
            if key == "scholar" and not host.startswith("scholar.google."):
                raise ValueError("scholar: must be a scholar.google.* link (link only, nothing is scraped)")
            if key == "github" and host not in ("github.com", "www.github.com"):
                raise ValueError("github: must be a github.com link")
            out[key] = url[:300]
        return out


class OnboardingIn(BaseModel):
    step: str
    data: ProfileIn = Field(default_factory=ProfileIn)
    skip: bool = False


class PersonaIn(BaseModel):
    pen_name: str = Field(min_length=3, max_length=60, pattern=r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{2,59}$")
    enabled: bool = True
    show_badges: list[Literal["orcid", "career", "industry"]] = Field(default_factory=list)


class ChapterIn(BaseModel):
    data: ProfileIn = Field(default_factory=ProfileIn)
    skip: bool = False


class PreviewIn(BaseModel):
    """Visibility choices not saved yet (empty: the saved ones)."""

    visibility: dict[str, Level] | None = None
