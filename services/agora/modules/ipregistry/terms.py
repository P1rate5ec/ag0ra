"""Terms layer: a small licence catalogue with machine-readable properties, and a compatibility check.

The plain summaries are not legal advice; commercial templates need a lawyer's drafting (docs/NEEDS_HUMAN.md).
"""
from __future__ import annotations

from datetime import date
from typing import Any

# commercial, derivatives, share_alike, attribution, research_only; field_of_use / expires_on are per attachment.
LICENCE_CATALOGUE: dict[str, dict[str, Any]] = {
    "CC-BY-4.0": {"name": "Creative Commons Attribution 4.0", "commercial": True, "derivatives": True,
                  "share_alike": False, "attribution": True, "research_only": False,
                  "summary": "Anyone may use and adapt it, including commercially, with credit."},
    "CC-BY-NC-4.0": {"name": "Creative Commons Attribution-NonCommercial 4.0", "commercial": False,
                     "derivatives": True, "share_alike": False, "attribution": True, "research_only": False,
                     "summary": "Use and adapt with credit, not for commercial purposes."},
    "CC0-1.0": {"name": "Creative Commons Zero 1.0 (public domain dedication)", "commercial": True,
                "derivatives": True, "share_alike": False, "attribution": False, "research_only": False,
                "summary": "No conditions."},
    "MIT": {"name": "MIT License", "commercial": True, "derivatives": True, "share_alike": False,
            "attribution": True, "research_only": False, "summary": "Permissive; keep the notice."},
    "Apache-2.0": {"name": "Apache License 2.0", "commercial": True, "derivatives": True, "share_alike": False,
                   "attribution": True, "research_only": False, "summary": "Permissive; keep notices; patent grant."},
    "research-only": {"name": "Research use only (Agora template, not lawyer-drafted yet)", "commercial": False,
                      "derivatives": True, "share_alike": False, "attribution": True, "research_only": True,
                      "summary": "Non-commercial research use only."},
    "commercial-field": {"name": "Commercial within a field of use (Agora template, not lawyer-drafted yet)",
                         "commercial": True, "derivatives": True, "share_alike": False, "attribution": True,
                         "research_only": False, "summary": "Commercial use limited to the named field of use."},
    "custom": {"name": "Custom text", "commercial": None, "derivatives": None, "share_alike": None,
               "attribution": None, "research_only": None, "summary": "See the custom text; properties unknown."},
}
ALIASES = {"CC-BY": "CC-BY-4.0", "CC-BY-NC": "CC-BY-NC-4.0", "CC0": "CC0-1.0", "APACHE": "Apache-2.0",
           "RESEARCH": "research-only", "COMMERCIAL": "commercial-field"}
PURPOSES = ("research", "commercial", "redistribution")


def normalize_key(key: str) -> str:
    k = (key or "").strip()
    k = ALIASES.get(k.upper(), k)
    if k not in LICENCE_CATALOGUE:
        raise ValueError(f"licence must be one of {', '.join(LICENCE_CATALOGUE)}")
    return k


def properties_for(key: str, field_of_use: str | None = None, expires_on: str | None = None,
                   overrides: dict | None = None) -> dict[str, Any]:
    k = normalize_key(key)
    base = {p: v for p, v in LICENCE_CATALOGUE[k].items() if p not in ("name", "summary")}
    if k == "commercial-field" and not (field_of_use or "").strip():
        raise ValueError("commercial-field licence needs field_of_use")
    if expires_on:
        date.fromisoformat(expires_on)  # raises ValueError on bad dates
    if k == "custom" and overrides:  # custom text may declare its properties; unknown stays None
        base.update({p: overrides[p] for p in base if p in overrides and isinstance(overrides[p], bool)})
    return {"licence_key": k, **base, "field_of_use": (field_of_use or None), "expires_on": expires_on or None}


def normalize_use(intended_use: dict | str) -> dict[str, Any]:
    use = {"purpose": intended_use} if isinstance(intended_use, str) else dict(intended_use or {})
    purpose = str(use.get("purpose") or "research")
    if purpose not in PURPOSES:
        raise ValueError(f"purpose must be one of {', '.join(PURPOSES)}")
    return {"purpose": purpose, "field": (use.get("field") or None), "on": use.get("on") or date.today().isoformat(),
            "derivative": bool(use.get("derivative", True))}


def terms_conflicts(parent_terms: dict | None, intended_use: dict | str) -> list[str]:
    """Machine-checkable conflicts between an upstream item's terms and an intended use. Codes, stable:
    missing_licence, unknown_properties, expired, research_only, non_commercial, field_of_use, no_derivatives,
    share_alike, attribution. `share_alike` / `attribution` are obligations, reported so the caller can warn."""
    use = normalize_use(intended_use)
    if not parent_terms:
        return ["missing_licence"]
    props = parent_terms.get("properties", parent_terms)
    out: list[str] = []
    exp = props.get("expires_on")
    if exp and str(exp) < str(use["on"]):
        out.append("expired")
    if props.get("commercial") is None:
        out.append("unknown_properties")
    commercial = use["purpose"] in ("commercial", "redistribution")
    if commercial and props.get("research_only"):
        out.append("research_only")
    elif commercial and props.get("commercial") is False:
        out.append("non_commercial")
    fou = props.get("field_of_use")
    if fou and use["purpose"] != "research" and (not use["field"] or str(use["field"]).lower() != str(fou).lower()):
        out.append("field_of_use")
    if use["derivative"] and props.get("derivatives") is False:
        out.append("no_derivatives")
    if props.get("share_alike") and (use["derivative"] or use["purpose"] == "redistribution"):
        out.append("share_alike")
    if props.get("attribution"):
        out.append("attribution")
    return out


OBLIGATIONS = {"share_alike", "attribution"}
