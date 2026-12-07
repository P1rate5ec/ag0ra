"""Rule check for requests (hazards, human subjects, protected species), coarse-location guard, metadata validation."""
from __future__ import annotations

import re
from typing import Any

HAZARD = re.compile(r"\b(toxic|explosive|explosion|radioactiv\w*|pathogen\w*|bio-?hazard\w*|corrosive|flammable|high[- ]voltage|mains|"
                    r"mercury|asbestos|lead solder|laser class [34]|pesticide|firearm|drone flight over|chemical synthesis)\b", re.IGNORECASE)
HUMAN = re.compile(r"\b(human subjects?|participants?|volunteers? (?:will|to)|survey(?:ing)? people|blood sample|saliva|interview(?:ing)? (?:people|patients)|"
                   r"patients?|children|minors|biometric|medical data|clinical)\b", re.IGNORECASE)
SPECIES = re.compile(r"\b(endangered|protected species|threatened species|nest(?:s|ing)? site|nesting|breeding colony|"
                     r"spotted owl|sea turtle|bat roost|handling wildlife|trap(?:ping)? animals?|capture animals?)\b", re.IGNORECASE)
LATLON = re.compile(r"-?\d{1,3}\.\d{3,}\s*[,; ]\s*-?\d{1,3}\.\d{3,}")
COORD_KEYS = {"lat", "lon", "lng", "latitude", "longitude", "coordinates", "coords", "gps", "location_exact", "address"}
EQUIPMENT_KINDS = ("telescope", "microscope", "3d_printer", "sdr", "weather_station", "electronics_bench", "camera", "audio_recorder", "other")
REQUEST_KINDS = ("observation", "build", "data_collection", "field_recording")
CREDIT_TYPES = ("acknowledgement", "co_authorship", "assists", "paid")
REGION_OK = re.compile(r"^[A-Za-z]{2}(-[A-Za-z0-9]{1,3})?$|^[A-Za-z][A-Za-z ,'-]{1,38}$")


def region_problem(region: str) -> str | None:
    if not region:
        return None
    if LATLON.search(region) or re.search(r"\d", region) and not re.match(r"^[A-Za-z]{2}-[A-Za-z0-9]{1,3}$", region):
        return "region must be coarse (country/province or city name); never coordinates or street addresses"
    if not REGION_OK.match(region):
        return "region must be a coarse place such as 'CA-ON' or 'Ontario'"
    return None


def check_request(text: str, hazards: bool, human: bool, species: bool) -> list[str]:
    reasons: list[str] = []
    if hazards or HAZARD.search(text):
        reasons.append("hazards")
    if human or HUMAN.search(text):
        reasons.append("human_subjects")
    if species or SPECIES.search(text):
        reasons.append("protected_species")
    try:
        from agora.modules.moderation import api as mod

        ok, why = mod.check_text(text)
        if not ok:
            reasons.append("moderation:" + ",".join(why)[:80])
    except Exception:  # noqa: BLE001
        reasons = list(reasons)  # moderation module unavailable: keyword rules still apply
    return reasons


def check_metadata(fmt: dict, meta: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    for k, v in meta.items():
        if k.lower() in COORD_KEYS:
            errs.append(f"{k}: precise locations are not accepted; give a coarse 'region'")
        if isinstance(v, str) and LATLON.search(v):
            errs.append(f"{k}: looks like precise coordinates; use a coarse region")
    fields = (fmt or {}).get("fields", {})
    for name, spec in fields.items():
        v = meta.get(name)
        if v is None:
            if spec.get("required", True):
                errs.append(f"missing {name}")
            continue
        t = spec.get("type", "string")
        if t in ("number", "integer") and (isinstance(v, bool) or not isinstance(v, int | float)):
            errs.append(f"{name}: expected {t}")
        elif t in ("number", "integer") and (("min" in spec and v < spec["min"]) or ("max" in spec and v > spec["max"])):
            errs.append(f"{name}: out of range")
        elif t == "string" and not isinstance(v, str):
            errs.append(f"{name}: expected string")
        elif t == "boolean" and not isinstance(v, bool):
            errs.append(f"{name}: expected boolean")
        elif t == "enum" and v not in spec.get("values", []):
            errs.append(f"{name}: must be one of {spec.get('values')}")
    if "region" in meta and isinstance(meta["region"], str) and (p := region_problem(meta["region"])):
        errs.append(p)
    return errs


def tier_for(accepted: int) -> str:
    return "trusted" if accepted >= 15 else "regular" if accepted >= 5 else "contributor" if accepted >= 1 else "newcomer"
