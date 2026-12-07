"""Tool bundles for a workspace (`infra/workspace-installs/`, the `agora-install` script and its catalogue).

The group picks fields and bundles when it creates a workspace; nothing installs otherwise. Cloud-init carries the
script and its two libraries (gzip+base64, ~17 KB) but NOT the catalogue (~760 KB, ~146 KB gzipped: too big for
provider user-data limits). At first boot `agora-install-bootstrap` downloads the catalogue from Agora's public
`GET /v1/workspaces/installs/catalog.json`, checks it against the SHA-256 written into user-data, then runs
`agora-install apply --yes <bundles> <tools>`. The catalogue is public data, so no token is needed, and the pin
means a changed or tampered download installs nothing.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field

INSTALL_SCRIPTS = (("agora-install", "/usr/local/sbin/agora-install", "0755"),
                   ("lib/methods.sh", "/usr/local/lib/agora-install/methods.sh", "0644"),
                   ("lib/licence.sh", "/usr/local/lib/agora-install/licence.sh", "0644"))
CATALOG_PATH_ON_SERVER = "/usr/local/share/agora-install/catalog.json"
INSTALLS_CONF = "/etc/agora/installs.json"
BASE_FIELDS = ("general", "ai", "data", "writing")  # always shown, whatever the group's fields (agora-install list)
MAX_BUNDLES, MAX_TOOLS, MAX_FIELDS = 30, 200, 20


class InstallsIn(BaseModel):
    """Tool bundles to install at first boot (from GET /workspaces/catalog `installs`). All optional."""
    fields: list[str] = Field(default=[], description="The group's fields; agora-install shows their bundles")
    bundles: list[str] = Field(default=[], description="Bundle ids (or 'recommended'); installs their listed tools")
    tools: list[str] = Field(default=[], description="Optional tools of the chosen bundles, ticked explicitly")
    with_optional: bool = Field(default=False, description="Install every optional tool of the chosen bundles")
    tiers: list[str] = Field(default=["open"], description="Licence tiers allowed (default open source only)")

    def selection(self) -> dict:
        return self.model_dump(include=set(InstallsIn.model_fields))


def installs_dir() -> Path:
    env = os.environ.get("AGORA_WORKSPACE_INSTALLS_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[4] / "infra" / "workspace-installs"


@lru_cache(maxsize=4)
def _load(path: str) -> tuple[bytes, dict, str]:
    raw = Path(path).read_bytes()
    return raw, json.loads(raw), hashlib.sha256(raw).hexdigest()


def _catalog_file() -> Path:
    return Path(os.environ.get("AGORA_WORKSPACE_INSTALLS_CATALOG") or installs_dir() / "catalog.json")


def catalog_bytes() -> bytes:
    return _load(str(_catalog_file()))[0]


def catalog() -> dict:
    return _load(str(_catalog_file()))[1]


def catalog_sha256() -> str:
    return _load(str(_catalog_file()))[2]


def available() -> bool:
    return _catalog_file().is_file()


def known_fields(cat: dict | None = None) -> list[str]:
    cat = cat or catalog()
    return sorted({f for b in cat["bundles"].values() for f in b.get("fields") or [b["field"]]})


def _bundle_tools(cat: dict, bundle: str) -> tuple[list[str], list[str]]:
    if bundle == "recommended":
        tools, opt = [], []
        for b in cat.get("recommended", []):
            t, o = _bundle_tools(cat, b)
            tools += t
            opt += o
        return tools, opt
    b = cat["bundles"][bundle]
    return list(b.get("tools") or []), list(b.get("optional") or [])


def validate(*, bundles: list[str] | None = None, fields: list[str] | None = None, tools: list[str] | None = None,
             with_optional: bool = False, tiers: list[str] | None = None) -> dict:
    """Check a selection against the catalogue and return it normalised (what gets stored on the workspace).
    Raises ValueError with a message for the user."""
    bundles, fields, tools = list(dict.fromkeys(bundles or [])), list(dict.fromkeys(fields or [])), \
        list(dict.fromkeys(tools or []))
    tiers = list(dict.fromkeys(tiers or ["open"]))
    if not (bundles or fields or tools):
        return {}
    if not available():
        raise ValueError("tool bundles are not available on this server (catalogue missing)")
    cat = catalog()
    if len(bundles) > MAX_BUNDLES or len(tools) > MAX_TOOLS or len(fields) > MAX_FIELDS:
        raise ValueError("too many bundles, tools or fields")
    bad = [f for f in fields if f not in set(known_fields(cat))]
    if bad:
        raise ValueError(f"unknown fields: {bad}")
    bad = [b for b in bundles if b != "recommended" and b not in cat["bundles"]]
    if bad:
        raise ValueError(f"unknown bundles: {bad}")
    bad = [t for t in tiers if t not in cat["tiers"]]
    if bad:
        raise ValueError(f"unknown tiers: {bad}")
    offered: set[str] = set()
    for b in bundles:
        t, o = _bundle_tools(cat, b)
        offered |= set(t) | set(o)
    bad = [t for t in tools if t not in offered]
    if bad:
        raise ValueError(f"tools not offered by the chosen bundles: {bad}")
    restricted = [t for t in tools if cat["tools"].get(t, {}).get("tier") == "restricted"]
    if restricted and "restricted" not in tiers:
        raise ValueError(f"restricted-licence tools need the restricted tier allowed: {restricted}")
    if tools and not bundles:
        raise ValueError("pick a bundle for these tools")
    return {"fields": fields, "bundles": bundles, "tools": tools, "with_optional": bool(with_optional),
            "tiers": tiers}


def apply_argv(sel: dict) -> list[str]:
    """The agora-install command the bootstrap runs (documentation and tests; the server builds it from the JSON)."""
    if not sel.get("bundles"):
        return []
    argv = ["agora-install", "apply", "--yes"]
    if sel.get("tiers") and sel["tiers"] != ["open"]:
        argv += ["--tiers", ",".join(sel["tiers"])]
    if sel.get("with_optional"):
        argv.append("--with-optional")
    return argv + list(sel["bundles"]) + list(sel.get("tools") or [])


def server_conf(sel: dict, catalog_url: str) -> str:
    """`/etc/agora/installs.json`: plain data the bootstrap reads with jq (never interpolated into shell)."""
    return json.dumps({"catalog_url": catalog_url, "catalog_sha256": catalog_sha256() if available() else "",
                       "allow_http": not catalog_url.startswith("https://") and _dev_url(catalog_url),
                       "bundles": sel.get("bundles", []), "tools": sel.get("tools", []),
                       "with_optional": bool(sel.get("with_optional")), "tiers": sel.get("tiers", ["open"])},
                      sort_keys=True)


def _dev_url(url: str) -> bool:
    from urllib.parse import urlparse

    return (urlparse(url).hostname or "") in ("localhost", "127.0.0.1")


def catalog_url(base_url: str) -> str:
    return base_url.rstrip("/") + "/v1/workspaces/installs/catalog.json"


def script_files() -> list[tuple[str, str, bytes]]:
    """(path on the server, permissions, content) for agora-install and its libraries."""
    root = installs_dir()
    return [(dest, perm, (root / src).read_bytes()) for src, dest, perm in INSTALL_SCRIPTS]


def gz_b64(data: bytes) -> str:
    return base64.b64encode(gzip.compress(data, compresslevel=9, mtime=0)).decode()


def web_catalog() -> dict | None:
    """What the create form needs: fields, bundles (with their default and optional tools), tiers, licence notes."""
    if not available():
        return None
    cat = catalog()
    used: set[str] = set()
    bundles = []
    for b in cat["bundles"].values():
        used |= set(b.get("tools") or []) | set(b.get("optional") or [])
        bundles.append({k: b.get(k) for k in ("id", "label", "summary", "field", "fields", "caveat", "requires",
                                               "tools", "optional")})
    keys = ("name", "tier", "licence", "licence_flag", "disk_gb", "gpu", "privacy_warning", "needs_account", "what")
    tools = {}
    for t in sorted(used):
        row = cat["tools"].get(t)
        if row is None:
            continue
        tools[t] = {k: row[k] for k in keys if row.get(k) not in (None, "", False, [], "none")}  # compact: ~half
        if len(tools[t].get("what", "")) > 160:
            tools[t]["what"] = tools[t]["what"][:157].rstrip() + "..."
    return {"fields": known_fields(cat), "base_fields": list(BASE_FIELDS), "bundles": bundles, "tools": tools,
            "tiers": cat["tiers"], "recommended": cat.get("recommended", []), "catalog_sha256": catalog_sha256(),
            "note": "Nothing installs unless you pick it. Bundles install their listed tools; optional tools only "
                    "when ticked. Only open-source tools install unless you allow other tiers. wall-e (agent "
                    "sandbox) is on by default on rented workspaces; admins can switch it off (logged)."}
