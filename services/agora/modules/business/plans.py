"""Business plans (approved by the founder 2026-12-06 for now, may change later; prices in CAD minor units, monthly).

Members are always free, including AI access. Only organisations pay. No plan, at any price, buys member search,
member lists, data exports, ad targeting on member data or AI profiling of members.
"""
from __future__ import annotations

from typing import Any

CATEGORIES = ("hiring", "consulting", "advisory", "beta_testing", "research_partnership", "pilot")
KINDS = ("startup", "business")
STAGES = ("idea", "pre_seed", "seed", "series_a", "growth", "established")

PLANS: dict[str, dict[str, Any]] = {
    "startup_free": {
        "label": "Startup listing", "price_minor": 0, "currency": "CAD", "kinds": ("startup",),
        "seats": 2, "open_briefs": 1, "contacts_per_month": 0, "verified_badge": False,
        "summary": "A startup page in the directory and one open brief. Members come to you.",
    },
    "startup_plus": {
        "label": "Startup", "price_minor": 4900, "currency": "CAD", "kinds": ("startup",),
        "seats": 5, "open_briefs": 5, "contacts_per_month": 15, "verified_badge": False,
        "summary": "Five briefs, five seats, and 15 intro requests a month to members who opted in.",
    },
    "business": {
        "label": "Business", "price_minor": 34900, "currency": "CAD", "kinds": ("startup", "business"),
        "seats": 10, "open_briefs": 20, "contacts_per_month": 75, "verified_badge": True,
        "summary": "Verified page, 20 briefs, 10 seats, 75 intro requests a month, aggregate brief stats.",
    },
    "partner": {
        "label": "Partner", "price_minor": None, "currency": "CAD", "kinds": ("startup", "business"),
        "seats": 50, "open_briefs": 100, "contacts_per_month": 300, "verified_badge": True,
        "summary": "From CAD 2,000/month: sponsored research rooms, private challenges, SSO, invoicing.",
    },
}

DEFAULT_PLAN = {"startup": "startup_free", "business": "business"}
ANNUAL_MONTHS_CHARGED = 10  # pay 10, get 12

NEVER_FOR_SALE = (
    "Searching or browsing members",
    "Member lists, exports or contact details",
    "Ads targeted with member data",
    "AI profiling of members",
    "Messages to members who did not opt in",
)


def plan(name: str) -> dict[str, Any]:
    return PLANS[name]


def public_plans() -> list[dict[str, Any]]:
    out = []
    for key, p in PLANS.items():
        out.append({"id": key, **{k: (list(v) if isinstance(v, tuple) else v) for k, v in p.items()}})
    return out
