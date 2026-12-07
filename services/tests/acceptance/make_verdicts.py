"""Run the acceptance suite and write one verdict JSON per feature into .agent_team/verdicts/.

Usage: cd services && .venv/bin/python -m tests.acceptance.make_verdicts
"""
from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

from tests.acceptance.criteria import BLOCKED, C

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / ".agent_team" / "verdicts"
XFAIL_DEF = {"test_ac_003_adult_confirmation_required": "DEF-001"}


def main() -> int:
    xml = Path("/tmp/acceptance-junit.xml")
    cmd = [sys.executable, "-m", "pytest", "tests/acceptance", "-q", "-p", "no:warnings", f"--junitxml={xml}"]
    proc = subprocess.run(cmd, cwd=ROOT / "services", capture_output=True, text=True, check=False)
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()
    results: dict[str, tuple[str, str]] = {}
    for case in ET.parse(xml).getroot().iter("testcase"):
        name = case.get("name", "")
        fail = case.find("failure") if case.find("failure") is not None else case.find("error")
        skipped = case.find("skipped")
        if fail is not None:
            results[name] = ("FAIL", (fail.get("message") or "")[:300])
        elif skipped is not None:  # xfail(strict) shows as skipped in junit
            results[name] = ("FAIL", f"known defect {XFAIL_DEF.get(name, '')}: xfail(strict) - " + (skipped.get("message") or "")[:200])
        else:
            results[name] = ("PASS", "")
    feats: dict[str, list[dict]] = defaultdict(list)
    for test, (cid, feat, text) in C.items():
        res, note = results.get(test, ("BLOCKED", "test not collected"))
        file = "test_sweep_authz.py" if test == "test_authorization_sweep" else next(
            (f.name for f in Path(__file__).parent.glob("test_*.py") if f"def {test}(" in f.read_text()), "?")
        feats[feat].append({"id": cid, "text": text, "result": res,
                            "command": f"cd services && .venv/bin/pytest 'tests/acceptance/{file}::{test}' -q -p no:warnings",
                            "exit_code": 0 if res == "PASS" else 1, "note": note})
    for cid, feat, text in BLOCKED:
        feats[feat].append({"id": cid, "text": text, "result": "BLOCKED", "command": "", "exit_code": None,
                            "note": "needs a real external server/device; never run against one"})
    OUT.mkdir(parents=True, exist_ok=True)
    for feat, crit in feats.items():
        n = {k: sum(1 for c in crit if c["result"] == k) for k in ("PASS", "FAIL", "BLOCKED")}
        (OUT / f"{feat}.json").write_text(json.dumps({
            "feature": feat, "verifier": "independent-verifier", "commit": commit, "criteria": crit,
            "summary": f"{n['PASS']} PASS, {n['FAIL']} FAIL, {n['BLOCKED']} BLOCKED (in-process, fakes for externals)"},
            indent=1) + "\n")
        print(feat, n)
    print("pytest exit", proc.returncode, proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else "")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
