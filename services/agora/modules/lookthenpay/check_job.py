"""Look Then Pay fixed check script, run INSIDE the sealed container. Standard library only.

`python -I -c <source> <assertions_json> <artifact_path> <out_dir>`: measures the artifact (sha256, format, row
count, columns, metrics) and writes ONLY `results.json` = {assertion_id: true|false}. No measured value, row or
sample leaves. Formats: CSV (header + rows), JSON (a list of objects, or an object with "rows" and/or "metrics").
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import sys


def measure(data: bytes) -> dict:
    facts: dict = {"sha256": hashlib.sha256(data).hexdigest()}
    text = data.decode("utf-8", errors="strict") if data else ""
    try:
        obj = json.loads(text)
    except ValueError:
        obj = None
    if isinstance(obj, (list, dict)):
        facts["format"] = "json"
        rows = obj if isinstance(obj, list) else obj.get("rows", [])
        if isinstance(rows, list):
            facts["rows"] = len(rows)
            if rows and isinstance(rows[0], dict):
                facts["columns"] = sorted(rows[0])
        if isinstance(obj, dict) and isinstance(obj.get("metrics"), dict):
            facts["metrics"] = obj["metrics"]
        return facts
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if header:
        facts.update(format="csv", columns=[h.strip() for h in header], rows=sum(1 for r in reader if r))
    return facts


def evaluate(assertions: list[dict], facts: dict) -> dict[str, bool]:
    out: dict[str, bool] = {}
    for a in assertions:
        kind, p = a["kind"], a.get("params", {})
        try:
            if kind == "row_count_at_least":
                ok = int(facts.get("rows", -1)) >= int(p["min"])
            elif kind == "columns_include":
                ok = set(p["columns"]) <= set(facts.get("columns", []))
            elif kind == "sha256_equals":
                ok = facts.get("sha256") == p["sha256"]
            elif kind == "metric_at_least":
                ok = float(facts.get("metrics", {}).get(p["metric"], float("-inf"))) >= float(p["min"])
            elif kind == "format_is":
                ok = facts.get("format") == p["format"]
            else:
                ok = False
        except (KeyError, TypeError, ValueError):
            ok = False
        out[str(a["id"])] = bool(ok)
    return out


def main(argv: list[str]) -> int:
    assertions = json.loads(argv[0])
    with open(argv[1], "rb") as f:
        data = f.read()
    try:
        facts = measure(data)
    except (UnicodeDecodeError, csv.Error):
        facts = {"sha256": hashlib.sha256(data).hexdigest()}
    with open(os.path.join(argv[2], "results.json"), "w", encoding="utf-8") as f:
        f.write(json.dumps(evaluate(assertions, facts), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
