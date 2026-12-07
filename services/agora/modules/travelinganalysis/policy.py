"""Manifest validation and result enforcement (schema, size caps, small-cell suppression, no free text)."""
from __future__ import annotations

import json
import os
import re

LANGUAGES = {"python", "r", "julia"}
TYPES = {"int", "float", "count", "category", "bool", "text"}
CAP_ROWS = 10_000
CAP_COLUMNS = 50
CAP_BYTES = 1_000_000
CATEGORY_MAX = 64
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
ENTRY = re.compile(r"^[A-Za-z0-9_./-]{1,200}$")


def min_count_floor() -> int:
    return int(os.environ.get("AGORA_TA_MIN_COUNT_FLOOR", "5"))


def validate_manifest(m: dict) -> tuple[dict, list[str]]:
    """-> (normalised manifest, problems)."""
    p: list[str] = []
    lang = str(m.get("language", "")).lower()
    if lang not in LANGUAGES:
        p.append(f"language must be one of {sorted(LANGUAGES)}")
    entry = str(m.get("entrypoint", ""))
    if not ENTRY.match(entry) or ".." in entry or entry.startswith("/"):
        p.append("entrypoint must be a relative path inside the archive")
    schema = m.get("output_schema") or {}
    cols = schema.get("columns") or []
    allow_text = bool(m.get("allow_free_text", False))
    norm_cols = []
    if not isinstance(cols, list) or not cols:
        p.append("output_schema.columns is required")
        cols = []
    for c in cols:
        name, typ = str((c or {}).get("name", "")), str((c or {}).get("type", ""))
        if not NAME.match(name):
            p.append(f"bad column name {name[:64]!r}")
        if typ not in TYPES:
            p.append(f"column {name[:64]}: type must be one of {sorted(TYPES)}")
        if typ == "text" and not allow_text:
            p.append(f"column {name[:64]}: free-text columns need allow_free_text (and the owner's approval)")
        norm_cols.append({"name": name, "type": typ})
    if len({c["name"] for c in norm_cols}) != len(norm_cols):
        p.append("duplicate column names")
    try:
        max_rows = int(schema.get("max_rows", 100))
        max_cols = int(schema.get("max_columns", len(norm_cols)))
        max_bytes = int(schema.get("max_bytes", 65_536))
    except (TypeError, ValueError):
        p.append("max_rows/max_columns/max_bytes must be integers")
        max_rows, max_cols, max_bytes = 0, 0, 0
    if not 1 <= max_rows <= CAP_ROWS:
        p.append(f"max_rows must be 1..{CAP_ROWS}")
    if not 1 <= max_cols <= CAP_COLUMNS or len(norm_cols) > max_cols:
        p.append(f"max_columns must be 1..{CAP_COLUMNS} and cover the declared columns")
    if not 1 <= max_bytes <= CAP_BYTES:
        p.append(f"max_bytes must be 1..{CAP_BYTES}")
    out = {"language": lang, "entrypoint": entry, "allow_free_text": allow_text,
           "output_schema": {"columns": norm_cols, "max_rows": max_rows, "max_columns": max_cols,
                             "max_bytes": max_bytes}}
    return out, p


def canonical(columns: list[str], rows: list[list]) -> bytes:
    return json.dumps({"columns": columns, "rows": rows}, sort_keys=True, separators=(",", ":")).encode()


def _check_cell(typ: str, v: object) -> bool:
    if v is None:
        return True
    if typ == "int":
        return isinstance(v, int) and not isinstance(v, bool)
    if typ == "count":
        return isinstance(v, int) and not isinstance(v, bool) and v >= 0
    if typ == "float":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if typ == "bool":
        return isinstance(v, bool)
    if typ == "category":
        return isinstance(v, str) and len(v) <= CATEGORY_MAX and "\n" not in v
    if typ == "text":
        return isinstance(v, str) and len(v) <= 2000
    return False


def enforce(manifest: dict, min_count: int, table: dict) -> tuple[list[str], list[list] | None, int, list[str]]:
    """Check a runner's table against the declared schema. -> (columns, rows or None, suppressed, violations).
    Any violation blocks the whole result (rows None): no partial release of a non-conforming table."""
    schema = manifest["output_schema"]
    declared = schema["columns"]
    names = [c["name"] for c in declared]
    v: list[str] = []
    cols = table.get("columns")
    rows = table.get("rows")
    if cols != names:
        v.append("columns differ from the declared schema")
    if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
        return names, None, 0, v + ["rows must be a list of lists"]
    if len(rows) > schema["max_rows"]:
        v.append(f"{len(rows)} rows exceed max_rows {schema['max_rows']}")
    if not v:
        for i, r in enumerate(rows):
            if len(r) != len(declared):
                v.append(f"row {i}: wrong width")
                break
            bad = [declared[j]["name"] for j, cell in enumerate(r) if not _check_cell(declared[j]["type"], cell)]
            if bad:
                v.append(f"row {i}: bad values in {bad[:5]}")
                break
    if v:
        return names, None, 0, v
    suppressed = 0
    out_rows = []
    count_idx = [j for j, c in enumerate(declared) if c["type"] == "count"]
    for r in rows:
        r2 = list(r)
        small = [j for j in count_idx if r2[j] is not None and 0 < r2[j] < min_count]
        if small:
            # suppress the small counts and every non-key numeric value in that row derived from them
            for j, c in enumerate(declared):
                if j in small or c["type"] in ("int", "float") and r2[j] is not None:
                    r2[j] = None
                    suppressed += 1
        out_rows.append(r2)
    size = len(canonical(names, out_rows))
    if size > schema["max_bytes"]:
        return names, None, 0, [f"{size} bytes exceed max_bytes {schema['max_bytes']}"]
    return names, out_rows, suppressed, []
