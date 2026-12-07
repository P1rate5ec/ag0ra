"""Pure score-sheet rules: schema validation, bounded precision, size caps. Numbers only; no free text."""
from __future__ import annotations

import hashlib
import json
import math
import re

MAX_FIELDS = 12
MAX_DECIMALS = 3
MAX_BYTES = 1024
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def validate_schema(schema: dict) -> dict:
    fields = schema.get("fields")
    if not isinstance(fields, list) or not 1 <= len(fields) <= MAX_FIELDS:
        raise ValueError(f"schema needs 1 to {MAX_FIELDS} fields")
    out, seen = [], set()
    for f in fields:
        name = str(f.get("name", ""))
        if not _NAME.match(name) or name in seen:
            raise ValueError("field names: lowercase identifiers, unique")
        seen.add(name)
        lo, hi = float(f.get("min", 0)), float(f.get("max", 1))
        dec = int(f.get("decimals", 2))
        if not (math.isfinite(lo) and math.isfinite(hi)) or lo >= hi:
            raise ValueError("min must be below max")
        if not 0 <= dec <= MAX_DECIMALS:
            raise ValueError(f"decimals must be 0..{MAX_DECIMALS}")
        out.append({"name": name, "min": lo, "max": hi, "decimals": dec})
    return {"fields": out}


def validate_sheet(schema: dict, sheet: dict) -> dict:
    """Return the sheet rounded to the agreed precision. Raises ValueError on any deviation."""
    fields = {f["name"]: f for f in schema["fields"]}
    if not isinstance(sheet, dict) or set(sheet) != set(fields):
        raise ValueError("sheet must have exactly the agreed fields")
    out = {}
    for name, f in fields.items():
        v = sheet[name]
        if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
            raise ValueError(f"{name}: numbers only")
        if not f["min"] <= v <= f["max"]:
            raise ValueError(f"{name}: out of range")
        out[name] = round(float(v), f["decimals"]) if f["decimals"] else round(v)
    if len(canonical(out)) > MAX_BYTES:
        raise ValueError("sheet too large")
    return out


def canonical(sheet: dict) -> bytes:
    return json.dumps(sheet, sort_keys=True, separators=(",", ":")).encode()


def sha256(sheet: dict) -> str:
    return hashlib.sha256(canonical(sheet)).hexdigest()
