"""Tiny data-format schema: {"fields": {name: {type, required, min, max, values}}, "max_rows": int}."""
from __future__ import annotations

from typing import Any

TYPES = ("number", "integer", "string", "boolean", "enum")


def check_schema(schema: dict) -> list[str]:
    errs: list[str] = []
    fields = schema.get("fields") if isinstance(schema, dict) else None
    if not isinstance(fields, dict) or not fields:
        return ["schema.fields must be a non-empty object"]
    if len(fields) > 100:
        errs.append("too many fields (max 100)")
    for name, spec in fields.items():
        if not isinstance(spec, dict) or spec.get("type") not in TYPES:
            errs.append(f"field {name!r}: type must be one of {', '.join(TYPES)}")
        elif spec["type"] == "enum" and not spec.get("values"):
            errs.append(f"field {name!r}: enum needs values")
    return errs


def _check_value(name: str, spec: dict, v: Any) -> str | None:
    t = spec["type"]
    if t in ("number", "integer"):
        if isinstance(v, bool) or not isinstance(v, int | float) or (t == "integer" and isinstance(v, float) and not v.is_integer()):
            return f"{name}: expected {t}"
        if "min" in spec and v < spec["min"]:
            return f"{name}: below min {spec['min']}"
        if "max" in spec and v > spec["max"]:
            return f"{name}: above max {spec['max']}"
    elif t == "string":
        if not isinstance(v, str) or len(v) > 2000:
            return f"{name}: expected string (max 2000 chars)"
    elif t == "boolean":
        if not isinstance(v, bool):
            return f"{name}: expected boolean"
    elif t == "enum" and v not in spec.get("values", []):
        return f"{name}: must be one of {spec.get('values')}"
    return None


def validate_rows(schema: dict, rows: Any) -> list[str]:
    if not isinstance(rows, list) or not rows:
        return ["data must be a non-empty list of rows"]
    max_rows = int(schema.get("max_rows", 10_000))
    if len(rows) > max_rows:
        return [f"too many rows (max {max_rows})"]
    fields = schema["fields"]
    errs: list[str] = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            errs.append(f"row {i}: not an object")
            continue
        for extra in set(row) - set(fields):
            errs.append(f"row {i}: unknown field {extra!r}")
        for name, spec in fields.items():
            if row.get(name) is None:
                if spec.get("required", True):
                    errs.append(f"row {i}: missing {name}")
                continue
            e = _check_value(name, spec, row[name])
            if e:
                errs.append(f"row {i}: {e}")
        if len(errs) >= 20:
            errs.append("more errors omitted")
            break
    return errs


def pool(schema: dict, per_lab: dict[str, list[dict]]) -> dict:
    """Pooled summary: per-field n/mean/min/max (numeric) or counts (others), plus per-lab row counts and means."""
    out: dict[str, Any] = {"labs": len(per_lab), "rows": sum(len(r) for r in per_lab.values()), "fields": {}, "per_lab": {}}
    for name, spec in schema["fields"].items():
        vals = [r[name] for rows in per_lab.values() for r in rows if r.get(name) is not None]
        if spec["type"] in ("number", "integer"):
            out["fields"][name] = ({"n": len(vals), "mean": sum(vals) / len(vals), "min": min(vals), "max": max(vals)}
                                   if vals else {"n": 0})
        else:
            counts: dict[str, int] = {}
            for v in vals:
                counts[str(v)] = counts.get(str(v), 0) + 1
            out["fields"][name] = {"n": len(vals), "counts": counts}
    for lab, rows in per_lab.items():
        d: dict[str, Any] = {"rows": len(rows)}
        for name, spec in schema["fields"].items():
            vals = [r[name] for r in rows if isinstance(r.get(name), int | float) and not isinstance(r.get(name), bool)]
            if spec["type"] in ("number", "integer") and vals:
                d[f"{name}_mean"] = sum(vals) / len(vals)
        out["per_lab"][lab] = d
    return out
