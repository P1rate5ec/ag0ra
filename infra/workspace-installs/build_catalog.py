#!/usr/bin/env python3
"""Build catalog.json for agora-install from the reviewed YAML sources.

Inputs (all in catalog/):
  research/{agents,ai,runtimes,fields,byo,audit}.yaml  what each tool is, licence, version, prose install notes
  recipes.yaml                                    hand-reviewed install recipes + extra tools + privacy defaults
  bundles.yaml                                    the bundles people pick, and the swap table (paid -> open)

Output: catalog.json (committed; agora-install reads it with jq). Run `python3 build_catalog.py --check` in CI
to fail when catalog.json is stale or a source is invalid.

Turning prose into recipes is deliberately conservative: only unambiguous package lists, pinned versions, pinned
docker tags and plain download URLs become automatic recipes. Everything else becomes a *guided* recipe (the
script prints what a person should do and installs nothing).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
CAT = HERE / "catalog"
RESEARCH = ["agents", "ai", "runtimes", "fields", "byo", "audit"]
OPTIONAL_ONLY = {"audit"}  # research files whose tools may only be offered as optional, never installed by default
METHODS = {"apt", "apt-repo", "binary", "uv-tool", "uv-pip", "pixi", "npm", "docker", "script", "guided"}
TIERS = ("open", "source-available", "free", "paid", "restricted")
TIER_OF_FLAG = {
    "none": "open", "copyleft": "open", "copyleft-network": "open",
    "source-available": "source-available",
    "proprietary-free": "free", "free-proprietary": "free",
    "proprietary-paid": "paid", "byo": "paid", "paid": "paid",
    "noncommercial": "restricted", "academic-only": "restricted", "model-terms": "restricted",
}
AI_CATS = {"agent-framework", "llm-ops", "vector-db", "speech", "local-inference", "ai-api"}

RE_VERSION = re.compile(r"^v?(\d+(?:\.\d+)+(?:[-.][0-9A-Za-z]+)*)")
RE_APT = re.compile(r"^[a-z0-9][a-z0-9+.\-]*(=[\w.:~+\-]+)?$")
RE_NPM = re.compile(r"^(@[a-z0-9][\w.\-~]*/)?[a-z0-9][\w.\-~]*(@[\w.\-]+)?$")
RE_PIP = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]*(\[[A-Za-z0-9,._\-]+\])?((==|>=|~=|<=|<|>)[\w.*+!\-]+)?$")
RE_PIXI = re.compile(r"^([a-z0-9\-]+::)?[A-Za-z0-9._\-]+([=<>!]=?[\w.*]+)?$")
RE_IMAGE = re.compile(r"^[a-z0-9.\-]+(:\d+)?(/[a-z0-9._\-]+)+:[\w][\w.\-]*$|^[a-z0-9._\-]+:[\w][\w.\-]*$")
RE_URL = re.compile(r"^https://[^\s<>()]+$")
RE_SAFE_CHECK = re.compile(r"^(command -v [A-Za-z0-9._+-]+|test -[efxd] [A-Za-z0-9_/.+-]+)"
                           r"( (\|\||&&) (command -v [A-Za-z0-9._+-]+|test -[efxd] [A-Za-z0-9_/.+-]+))*$")
MOVING_TAGS = {"latest", "main", "master", "stable", "nightly", "edge", "dev"}


def _head(spec: str) -> str:
    """The part of a prose spec before any explanation."""
    spec = str(spec or "")
    for stop in ("(", ";", " then ", " + ", " or ", "; "):
        i = spec.find(stop)
        if i > 0:
            spec = spec[:i]
    return spec.strip()


def _pinned_version(tool: dict) -> str | None:
    m = RE_VERSION.match(str(tool.get("version") or "").strip())
    return m.group(1) if m else None


def _tier(tool: dict) -> str:
    if tool.get("tier") in ("byo", "paid"):
        return "paid"
    if tool.get("tier") in ("free-proprietary",):
        return "free"
    return TIER_OF_FLAG.get(str(tool.get("licence_flag") or "none"), "open")


def _default_env(tool: dict) -> str:
    if tool.get("category") in AI_CATS:
        return "ai"
    fields = [f for f in tool.get("fields") or [] if f != "general"]
    return fields[0] if fields else "general"


def guided(reason: str, tool: dict) -> dict:
    inst = tool.get("install") or {}
    text = " ".join(str(x) for x in (inst.get("spec"), inst.get("notes")) if x)
    return {"method": "guided", "reason": reason, "guide": text.strip() or "See the source link."}


def link_out(tool: dict) -> dict:
    """A tool with no Linux build: nothing to install; point members to their own computer and the open options."""
    alts = ", ".join(tool.get("oss_alternatives") or [])
    inst = tool.get("install") or {}
    text = " ".join(str(x) for x in (tool.get("byo"), inst.get("spec"), inst.get("notes")) if x).strip()
    if alts:
        text += f" Open options in this catalogue: {alts}."
    return {"method": "guided", "link_out": True, "check": None,
            "reason": "not available on Linux: use it on your own computer", "guide": text or "See the source link."}


def auto_recipe(tool: dict) -> dict:
    """Derive a recipe from a research entry, or a guided one when the prose is not unambiguous."""
    inst = tool.get("install") or {}
    method = inst.get("method")
    spec = str(inst.get("spec") or "")
    head = _head(spec)
    ver = _pinned_version(tool)
    if method == "apt":
        pkgs = head.replace(",", " ").split()
        if pkgs and all(RE_APT.match(p) for p in pkgs):
            return {"method": "apt", "packages": pkgs}
        return guided("apt spec needs a person to read it", tool)
    if method == "npm":
        pkgs = head.split()
        if pkgs and all(RE_NPM.match(p) for p in pkgs):
            if len(pkgs) == 1 and "@" not in pkgs[0][1:] and ver:
                pkgs = [f"{pkgs[0]}@{ver}"]
            return {"method": "npm", "packages": pkgs}
        return guided("npm spec needs a person to read it", tool)
    if method in ("uv-tool", "uv-pip"):
        main_part, _, with_part = head.partition("--with")
        words, extra = main_part.split(), with_part.replace("--with", " ").split()
        if words and all(RE_PIP.match(p) for p in words + extra):
            if len(words) == 1 and not re.search(r"[=<>~]", words[0]) and ver:
                words = [f"{words[0]}=={ver}"]
            r = {"method": method, "packages": words}
            if extra and method == "uv-tool":
                r["with"] = extra  # extra packages inside the first tool's environment
            elif extra:
                r["packages"] = words + extra
            if method == "uv-pip":
                r["env"] = _default_env(tool)
            return r
        return guided(f"{method} spec needs a person to read it", tool)
    if method == "pixi":
        words = head.split()
        if words and all(RE_PIXI.match(p) for p in words):
            return {"method": "pixi", "packages": words, "env": _default_env(tool)}
        return guided("pixi spec needs a person to read it", tool)
    if method == "docker":
        img = head.split()[0] if head.split() else ""
        if RE_IMAGE.match(img) and img.rsplit(":", 1)[1] not in MOVING_TAGS and "compose" not in spec.lower():
            return {"method": "docker", "image": img}
        return guided("multi-container app or moving tag: needs a reviewed compose recipe", tool)
    if method == "binary":
        if RE_URL.match(spec.strip()) and spec.strip().endswith(".deb"):
            return {"method": "binary", "url": spec.strip(), "format": "deb", "sha256": inst.get("sha256")}
        return guided("download needs a reviewed recipe (unpack path, checksum)", tool)
    if method == "apt-repo":
        repo = inst.get("repo") or {}
        pkgs = head.replace(",", " ").split()
        line = str(repo.get("line") or "")
        if (str(repo.get("key_url", "")).startswith("https://") and line.startswith("deb ")
                and pkgs and all(RE_APT.match(p) for p in pkgs)):
            keyring = f"/etc/apt/keyrings/agora-{tool['id']}.gpg"
            line = re.sub(r"signed-by=[^\s\]]+", f"signed-by={keyring}", line)
            line = line.replace("$(dpkg --print-architecture)", "amd64").replace("$(ARCH)", "amd64")
            fpr = (repo.get("fingerprint") or "").replace(" ", "").upper() or None
            return {"method": "apt-repo", "packages": pkgs,
                    "repo": {"key_url": repo["key_url"], "fingerprint": fpr, "line": line,
                             "fingerprint_source": "research notes (confirm on first fetch)" if fpr else None}}
        return guided("third-party apt repo needs a reviewed recipe", tool)
    if method == "script":
        return guided("installer script: needs a reviewed recipe with a pinned checksum", tool)
    return guided("manual install (licence, registration or desktop app)", tool)


def generated_check(tid: str, r: dict) -> str | None:
    m = r["method"]
    if m in ("apt", "apt-repo"):
        names = [p.split("=")[0] for p in r["packages"]]
        return " && ".join(f"dpkg-query -W -f='${{Status}}' {n} 2>/dev/null | grep -q 'ok installed'" for n in names)
    if m == "npm":
        parts = []
        for p in r["packages"]:
            at = p.find("@", 1)
            name, ver = (p[:at], p[at + 1:]) if at > 0 else (p, "")
            pj = f"/opt/agora/npm/lib/node_modules/{name}/package.json"
            parts.append(f"jq -e --arg v '{ver}' '$v == \"\" or .version == $v' {pj} >/dev/null 2>&1")
        return " && ".join(parts)
    if m in ("uv-tool", "uv-pip", "pixi"):
        return None  # the script checks these against the environment's own metadata
    if m == "docker":
        return f"docker image inspect {r['image']} >/dev/null 2>&1"
    if m in ("binary", "script"):
        return f"test -f /var/lib/agora-install/done/{tid}"
    return None


def load_yaml(path: Path):
    with path.open() as fh:
        return yaml.safe_load(fh)


def build() -> dict:
    tools: dict[str, dict] = {}
    for name in RESEARCH:
        for t in load_yaml(CAT / "research" / f"{name}.yaml")["tools"]:
            if t["id"] in tools:  # first file wins; keep extra facts from later ones
                tools[t["id"]].setdefault("oss_alternatives", t.get("oss_alternatives"))
                continue
            t["_source_file"] = name
            tools[t["id"]] = t
    rec = load_yaml(CAT / "recipes.yaml")
    for t in rec.get("extra_tools", []):
        if t["id"] in tools:
            raise ValueError(f"extra tool {t['id']} already exists")
        t["_source_file"] = "recipes"
        tools[t["id"]] = t
    out: dict[str, dict] = {}
    for tid, t in sorted(tools.items()):
        if tid in rec.get("recipes", {}):
            r = dict(rec["recipes"][tid])
        elif str(t.get("runs_on_server", "")).lower() == "no":
            r = link_out(t)
        else:
            r = auto_recipe(t)
        if r["method"] not in METHODS:
            raise ValueError(f"{tid}: unknown method {r['method']}")
        r["reviewed"] = tid in rec.get("recipes", {})
        base = {"npm": "nodejs-lts", "uv-tool": "uv", "uv-pip": "uv", "pixi": "pixi", "apt-repo": "base-cli",
                "binary": "base-cli", "script": "base-cli"}.get(r["method"])
        if base and base != tid and tid not in ("base-cli",) and base not in r.get("needs", []):
            r["needs"] = [base] + list(r.get("needs", []))
        tier = _tier(t)
        r.setdefault("check", generated_check(tid, r) or (t.get("check") if r["method"] == "guided" else None))
        if r["method"] == "guided" and r.get("check") and not RE_SAFE_CHECK.match(str(r["check"])):
            r["check"] = None  # only simple, side-effect-free checks run for guided tools
        out[tid] = {
            "id": tid, "name": t.get("name", tid), "what": t.get("what", ""), "category": t.get("category", ""),
            "fields": t.get("fields") or ["general"], "tier": tier, "licence": str(t.get("licence", "")),
            "licence_flag": t.get("licence_flag") or t.get("tier") or "", "licence_notes": t.get("licence_notes", ""),
            "version": str(t.get("version", "")), "gpu": t.get("gpu", "none") or "none",
            "gui": bool(t.get("gui", False)), "disk_gb": float(t.get("disk_gb") or 0.1),
            "wall_e": bool(t.get("wall_e", False)), "needs_account": bool(t.get("needs_account", tier == "paid")),
            "security_notes": t.get("security_notes", ""), "telemetry": t.get("network_telemetry", ""),
            "runs_on_server": t.get("runs_on_server", ""), "byo": t.get("byo", ""), "cost": t.get("cost", ""),
            "oss_alternatives": t.get("oss_alternatives") or [], "source": t.get("source", ""),
            "verified": bool(t.get("verified", False)), "from": t["_source_file"], "recipe": r,
            "privacy_warning": rec.get("privacy_warnings", {}).get(tid, ""),
        }
    bundles = load_yaml(CAT / "bundles.yaml")
    validate(out, bundles)
    return {
        "schema": 1,
        "generated_from": _inputs_digest(),
        "tiers": list(TIERS),
        "privacy_env": rec.get("privacy_env", {}),
        "tools": out,
        "bundles": {b["id"]: {**b, "fields": [b.get("field", "general")] + list(b.get("also_fields") or []),
                              "tools": list(b.get("tools") or []), "optional": list(b.get("optional") or [])}
                    for b in bundles["bundles"]},
        "recommended": bundles["recommended"],
        "swaps": bundles.get("swaps", []),
    }


def validate(tools: dict, bundles: dict) -> None:
    errors = []
    ids = set()
    for b in bundles["bundles"]:
        if b["id"] in ids or b["id"] in tools:
            errors.append(f"bundle id {b['id']} clashes")
        ids.add(b["id"])
        for k in ("label", "summary", "tools"):
            if k not in b:
                errors.append(f"bundle {b['id']} lacks {k}")
        for tid in (b.get("tools") or []) + (b.get("optional") or []):
            if tid not in tools:
                errors.append(f"bundle {b['id']}: unknown tool {tid}")
        for tid in b.get("tools") or []:
            if tid in tools and tools[tid]["from"] in OPTIONAL_ONLY:
                errors.append(f"bundle {b['id']}: {tid} comes from the field audit and may only be optional")
    for bid in bundles["recommended"]:
        if bid not in ids:
            errors.append(f"recommended: unknown bundle {bid}")
    for s in bundles.get("swaps", []):
        for tid in s.get("open", []):
            if tid not in tools and tid not in ids:
                errors.append(f"swap {s['paid']}: unknown open tool {tid}")
    for tid in rec_privacy_ids(tools):
        errors.append(f"privacy_warnings: unknown tool {tid}")
    for tid, t in tools.items():
        for dep in t["recipe"].get("needs", []):
            if dep not in tools:
                errors.append(f"{tid}: needs unknown {dep}")
        r = t["recipe"]
        if r["method"] == "docker" and r["image"].rsplit(":", 1)[-1] in MOVING_TAGS:
            errors.append(f"{tid}: moving docker tag")
        if r["method"] in ("binary", "script") and not str(r.get("url", "")).startswith("https://"):
            errors.append(f"{tid}: download must be https")
    if errors:
        raise ValueError("catalogue invalid:\n  " + "\n  ".join(errors))


def rec_privacy_ids(tools: dict) -> list[str]:
    rec = load_yaml(CAT / "recipes.yaml")
    return [tid for tid in rec.get("privacy_warnings", {}) if tid not in tools]


def _inputs_digest() -> str:
    h = hashlib.sha256()
    for p in sorted((CAT / "research").glob("*.yaml")) + [CAT / "recipes.yaml", CAT / "bundles.yaml"]:
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="fail if catalog.json is out of date")
    ap.add_argument("--out", default=str(HERE / "catalog.json"))
    args = ap.parse_args()
    text = json.dumps(build(), indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    out = Path(args.out)
    if args.check:
        if not out.exists() or out.read_text() != text:
            print("catalog.json is stale: run python3 build_catalog.py", file=sys.stderr)
            return 1
        return 0
    out.write_text(text)
    data = json.loads(text)
    auto = sum(1 for t in data["tools"].values() if t["recipe"]["method"] != "guided")
    print(f"wrote {out}: {len(data['tools'])} tools ({auto} automatic, {len(data['tools']) - auto} guided), "
          f"{len(data['bundles'])} bundles")
    return 0


if __name__ == "__main__":
    sys.exit(main())
