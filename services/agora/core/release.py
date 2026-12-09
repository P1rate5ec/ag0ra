"""Release registry (Kimi V1 plan, Phase 0 + rolling-release channels; third-pass audit N3).

Every package under `agora/modules` has a release channel in `agora/release_manifest.json`:

- `core`  always on for every member (the launch loop: profile -> discovery -> request -> connection -> group, feed,
          chat, plus the safety/infrastructure modules). Cannot be switched off by configuration.
- `off`   source only: its routes answer 404 to everyone, its event handlers, periodic jobs and side effects do not
          run, and calls into its `api.py` raise `FeatureUnavailable` (except data-protection calls: export, delete,
          erase, revoke). The code stays; nothing is deleted.
- `labs`  staff (admin/moderator) and invited testers (the labs cohort) only.
- `alpha` labs + the alpha cohort.        `beta`  alpha + the beta cohort.        `ga`  every member.

A module that is not `off` is RUNNING: its handlers, jobs and side effects run for everyone (they are background
work, not entitlements; see docs/RELEASE.md for what a promotion review must check). Only routes are cohort-gated.

Money modules (`"money": true`: payments, escrow, lookthenpay) are forced `off` whatever the manifest or the
environment says until AGORA_PAYMENTS_ACTIVATED=1 (Phase 0 item 1). A module whose `requires` entry is off is off.

Configuration (process environment, read on every call so tests and operators see changes at once):
- AGORA_RELEASE_MANIFEST      path of another manifest file (default: the bundled one). Missing or invalid in
                              production refuses startup (fail closed); elsewhere every non-core module is off.
- AGORA_FEATURES_ENABLED      "" or "launch" = the manifest; "all" = every module `ga` (tests, local exploration;
                              refused in production); else a comma list of `module` (= ga) or `module=channel`.
- AGORA_FEATURE_<MODULE>      channel for one module (wins over the list), e.g. AGORA_FEATURE_VAULT=labs.
- AGORA_PAYMENTS_ACTIVATED=1  lets money modules leave `off` (only after the payment activation gate).
- AGORA_RELEASE_COHORT_LABS / _ALPHA / _BETA   comma lists of user ids, added to the manifest's cohorts.
- AGORA_FEATURE_COHORT_<MODULE>               user ids allowed into that one module while it is labs/alpha/beta.
Keycloak realm roles `agora-labs`, `agora-alpha`, `agora-beta` put a member in that cohort too.
"""
from __future__ import annotations

import json
import logging
import os
import pkgutil
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

log = logging.getLogger("agora.release")

CHANNELS = ("off", "labs", "alpha", "beta", "ga", "core")
COHORT_CHANNELS = ("labs", "alpha", "beta")
STAFF_ROLES = frozenset({"admin", "moderator"})
COHORT_ROLES = {"labs": "agora-labs", "alpha": "agora-alpha", "beta": "agora-beta"}
DEFAULT_MANIFEST = Path(__file__).resolve().parent.parent / "release_manifest.json"
BLOCKERS_FILE = Path(__file__).resolve().parent.parent / "release_blockers.md"

# Events whose subscribers run even in an `off` module: account lifecycle (ban, deactivation, deletion) must reach
# every table, or a member's data in a switched-off module would survive their deletion or ban.
ALWAYS_EVENTS = frozenset({"user.deleted", "user.banned", "user.unbanned", "user.deactivated", "user.reactivated"})
# Protective subscribers (revoke access) that run even when their module is off ("module.handlers:qualname").
ALWAYS_HANDLERS = frozenset({
    "agora.modules.byoagent.handlers:on_member_left",  # an owner leaving a group takes their agents' grants along
    "agora.modules.workspaces.handlers:_member_left",  # ... and their mesh devices
})
# `api.py` functions that stay callable in an `off` module: data protection (export, deletion, erasure, revocation).
ALWAYS_API_PREFIXES = ("export_user", "delete_user", "erase_user", "revoke")


# Used only when the manifest cannot be read (dev; production refuses to start): the launch core stays on.
CORE_FALLBACK = frozenset({"account", "bridge", "chat", "chatfilter", "feed", "governance", "groups", "integrations",
                           "matching", "meet", "moderation", "notifications", "profile", "reconcile", "requests",
                           "search", "security", "staffaudit", "support", "tripwire", "waitlist"})


class ReleaseConfigError(RuntimeError):
    """The manifest is missing or invalid (production refuses to start)."""


@dataclass(frozen=True)
class ModuleRelease:
    name: str
    channel: str  # effective channel
    declared: str  # channel in the manifest
    source: str = "manifest"  # manifest | AGORA_FEATURES_ENABLED | AGORA_FEATURE_<M> | default
    reason: str = ""  # why the effective channel differs from the requested one
    money: bool = False
    providers: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()
    disposition: str = ""

    @property
    def running(self) -> bool:
        return self.channel != "off"


@dataclass(frozen=True)
class ReleaseState:
    modules: dict[str, ModuleRelease]
    cohorts: dict[str, frozenset[str]]
    module_cohorts: dict[str, frozenset[str]]
    payments_activated: bool
    manifest_path: str
    mode: str  # launch | all | custom
    problems: tuple[str, ...] = ()  # refuse startup in production
    warnings: tuple[str, ...] = field(default=())

    def channel(self, name: str) -> str:
        m = self.modules.get(name)
        return m.channel if m else "off"


# ---- manifest ---------------------------------------------------------------------------------------------------
def discover_modules() -> list[str]:
    import agora.modules

    return sorted(m.name for m in pkgutil.iter_modules(agora.modules.__path__) if m.ispkg)


@lru_cache(maxsize=8)
def _read_manifest(path: str) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError) as exc:
        raise ReleaseConfigError(f"release manifest {path} unreadable: {type(exc).__name__}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("modules"), dict):
        raise ReleaseConfigError(f"release manifest {path} has no 'modules' object")
    for name, entry in data["modules"].items():
        if not isinstance(entry, dict) or entry.get("channel") not in CHANNELS:
            raise ReleaseConfigError(f"release manifest {path}: module {name} has no valid channel")
    return data


def manifest_path() -> str:
    return os.environ.get("AGORA_RELEASE_MANIFEST", "").strip() or str(DEFAULT_MANIFEST)


def _ids(value: str) -> frozenset[str]:
    return frozenset(v.strip() for v in value.replace(" ", ",").split(",") if v.strip())


def _on(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def _env_key() -> tuple[tuple[str, str], ...]:
    return tuple(sorted((k, v) for k, v in os.environ.items()
                        if k.startswith(("AGORA_FEATURE", "AGORA_RELEASE_", "AGORA_PAYMENTS_ACTIVATED"))
                        or k == "AGORA_ENV"))


def _requested(names: list[str], manifest: dict[str, Any], problems: list[str],
               warnings: list[str]) -> tuple[dict[str, tuple[str, str]], str]:
    """{module: (requested channel, source)} from the manifest and the environment; and the mode."""
    entries = manifest.get("modules", {})
    req: dict[str, tuple[str, str]] = {}
    for n in names:
        if n in entries:
            req[n] = (entries[n]["channel"], "manifest")
        else:
            req[n] = ("off", "default")
            warnings.append(f"module {n} is not in the release manifest: off")
    raw = os.environ.get("AGORA_FEATURES_ENABLED", "").strip()
    mode = "launch"
    if raw.lower() == "all":
        mode = "all"
        for n in names:
            if req[n][0] != "core":
                req[n] = ("ga", "AGORA_FEATURES_ENABLED")
    elif raw and raw.lower() != "launch":
        mode = "custom"
        for item in (i.strip() for i in raw.split(",")):
            if not item:
                continue
            name, _, ch = item.partition("=")
            _set(req, name.strip(), (ch.strip() or "ga").lower(), "AGORA_FEATURES_ENABLED", problems)
    for key, value in os.environ.items():
        if key.startswith("AGORA_FEATURE_") and not key.startswith("AGORA_FEATURE_COHORT_"):
            mode = "custom" if mode == "launch" else mode
            _set(req, key[len("AGORA_FEATURE_"):].lower(), value.strip().lower(), key, problems)
    return req, mode


def _set(req: dict[str, tuple[str, str]], name: str, channel: str, source: str, problems: list[str]) -> None:
    if name not in req:
        problems.append(f"{source}: unknown module {name!r}")
        return
    if channel not in CHANNELS:
        problems.append(f"{source}: unknown channel {channel!r} for {name} (one of {', '.join(CHANNELS)})")
        return
    if req[name][0] == "core" and channel != "core":
        problems.append(f"{source}: {name} is a core module and cannot be switched to {channel}")
        return
    if channel == "core" and req[name][0] != "core":
        problems.append(f"{source}: {name} is not a core module (use ga)")
        return
    req[name] = (channel, source)


def _build() -> ReleaseState:
    from .config import get_settings

    names = discover_modules()
    problems: list[str] = []
    warnings: list[str] = []
    path = manifest_path()
    try:
        manifest = _read_manifest(path)
    except ReleaseConfigError as exc:
        problems.append(str(exc))
        warnings.append("no usable release manifest: only the launch core is on")
        manifest = {"modules": {n: {"channel": "core"} for n in CORE_FALLBACK}}
    req, mode = _requested(names, manifest, problems, warnings)
    entries = manifest.get("modules", {})
    paid = _on(os.environ.get("AGORA_PAYMENTS_ACTIVATED"))
    out: dict[str, ModuleRelease] = {}
    for n in names:
        e = entries.get(n, {})
        channel, source = req[n]
        reason = ""
        if e.get("money") and channel != "off" and not paid:
            channel, reason = "off", "money module: AGORA_PAYMENTS_ACTIVATED is not set"
        out[n] = ModuleRelease(n, channel, e.get("channel", "off"), source, reason, bool(e.get("money")),
                               tuple(e.get("providers") or ()), tuple(e.get("requires") or ()),
                               str(e.get("disposition", "")))
    changed = True
    while changed:  # a module whose hard dependency is off is off
        changed = False
        for n, m in out.items():
            missing = [r for r in m.requires if r in out and not out[r].running]
            if m.running and m.channel != "core" and missing:
                out[n] = ModuleRelease(n, "off", m.declared, m.source, f"requires {', '.join(missing)} (off)",
                                       m.money, m.providers, m.requires, m.disposition)
                changed = True
    cohorts = {c: frozenset(manifest.get("cohorts", {}).get(c) or ())
               | _ids(os.environ.get(f"AGORA_RELEASE_COHORT_{c.upper()}", "")) for c in COHORT_CHANNELS}
    per_module = {k[len("AGORA_FEATURE_COHORT_"):].lower(): _ids(v) for k, v in os.environ.items()
                  if k.startswith("AGORA_FEATURE_COHORT_")}
    if get_settings().is_production and mode == "all":
        problems.append("AGORA_FEATURES_ENABLED=all is not allowed in production: list the modules (docs/RELEASE.md)")
    return ReleaseState(out, cohorts, per_module, paid, path, mode, tuple(problems), tuple(warnings))


_cache: tuple[Any, ReleaseState] | None = None


def state() -> ReleaseState:
    global _cache
    key = (_env_key(), manifest_path())
    if _cache is None or _cache[0] != key:
        _cache = (key, _build())
    return _cache[1]


def reload() -> ReleaseState:
    global _cache
    _cache = None
    _read_manifest.cache_clear()
    return state()


def problems() -> list[str]:
    """Startup refusals (production): bad manifest, unknown module or channel in the environment, 'all'."""
    return list(state().problems)


# ---- queries ----------------------------------------------------------------------------------------------------
def channel(name: str) -> str:
    return state().channel(name)


def is_running(name: str) -> bool:
    """True unless the module is `off` (handlers, jobs, side effects and api calls run)."""
    return channel(name) != "off"


def module_of(obj: Any) -> str | None:
    """`agora.modules.<m>...` -> m for a function, module or dotted name; None for core code."""
    dotted = obj if isinstance(obj, str) else getattr(obj, "__module__", "") or ""
    parts = dotted.split(".")
    return parts[2] if len(parts) > 2 and parts[0] == "agora" and parts[1] == "modules" else None


def callable_running(fn: Any) -> bool:
    m = module_of(fn)
    return m is None or is_running(m)


def is_staff(principal: Any) -> bool:
    return bool(STAFF_ROLES & set(getattr(principal, "roles", ()) or ()))


def in_cohort(principal: Any, module: str, ch: str) -> bool:
    """Whether `principal` is in a cohort that `ch` admits (labs < alpha < beta) or in the module's own cohort."""
    if principal is None:
        return False
    st = state()
    uid = getattr(principal, "user_id", None)
    roles = set(getattr(principal, "roles", ()) or ())
    if uid in st.module_cohorts.get(module, frozenset()):
        return True
    admitted = COHORT_CHANNELS[: COHORT_CHANNELS.index(ch) + 1] if ch in COHORT_CHANNELS else ()
    return any(uid in st.cohorts.get(c, frozenset()) or COHORT_ROLES[c] in roles for c in admitted)


def may_use(module: str, principal: Any | None) -> bool:
    """May this caller use the module's routes? core/ga: everyone; labs/alpha/beta: staff + cohorts; off: no one."""
    ch = channel(module)
    if ch in ("core", "ga"):
        return True
    if ch == "off" or principal is None:
        return False
    return is_staff(principal) or in_cohort(principal, module, ch)


def usable_modules(principal: Any | None) -> dict[str, str]:
    """{module: channel} for every module this caller may use (what GET /v1/features answers)."""
    return {n: m.channel for n, m in state().modules.items() if may_use(n, principal)}


# ---- background work ------------------------------------------------------------------------------------------
handler_skips: Counter[str] = Counter()  # "<event>:<module>" -> subscribers skipped because the module is off


def handler_allowed(event_type: str, fn: Any) -> bool:
    """Run this event subscriber? Yes for core code, running modules, lifecycle events and protective handlers."""
    m = module_of(fn)
    if m is None or is_running(m) or event_type in ALWAYS_EVENTS:
        return True
    if f"{getattr(fn, '__module__', '')}:{getattr(fn, '__qualname__', '')}" in ALWAYS_HANDLERS:
        return True
    handler_skips[f"{event_type}:{m}"] += 1
    return False


def job_module(job: Any) -> str | None:
    """The module a periodic job belongs to (from its function, its registry source or its name)."""
    m = module_of(getattr(job, "func", None)) if getattr(job, "func", None) is not None else None
    if m is None:
        src = str(getattr(job, "source", "") or "").split(".")[0]
        prefix = str(getattr(job, "name", "")).split(".")[0]
        names = set(state().modules)
        m = src if src in names else (prefix if prefix in names else None)
    return m


def job_allowed(job: Any) -> bool:
    m = job_module(job)
    return m is None or is_running(m)


def provider_modes() -> dict[str, str]:
    """{provider feature key: "fake" | "real"} with the current settings (core.config.selected_fakes)."""
    from .config import FAKE_KEYS, get_settings, selected_fakes

    fakes = selected_fakes(get_settings())
    return {k: ("fake" if k in fakes else "real") for k in FAKE_KEYS}


def idle_provider_keys() -> set[str]:
    """Provider keys used only by `off` modules: a fake there cannot be reached, so production need not refuse it."""
    users: dict[str, list[str]] = {}
    for n, m in state().modules.items():
        for key in m.providers:
            users.setdefault(key, []).append(n)
    return {k for k, mods in users.items() if mods and not any(is_running(n) for n in mods)}


def blockers() -> list[str]:
    """Known release blockers: the bullet lines of agora/release_blockers.md (kept next to the manifest)."""
    try:
        text = BLOCKERS_FILE.read_text()
    except OSError:
        return []
    return [line[2:].strip() for line in text.splitlines() if line.startswith("- ")]


def release_sha() -> str:
    sha = os.environ.get("AGORA_RELEASE_SHA", "").strip()
    if sha:
        return sha[:64]
    try:
        import subprocess

        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parent, capture_output=True,
                             text=True, timeout=2, check=False)
        return out.stdout.strip()[:64] or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"
