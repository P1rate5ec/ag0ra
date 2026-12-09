"""Server-side enforcement of the release registry (agora.core.release): third-pass audit N3, Kimi Phase 0 exit gate.

1. `ReleaseGateMiddleware` (pure ASGI, innermost, before routing, body parsing and validation): a request to
   `/v1/<module>/...` of a module the caller may not use is answered **404 {"detail": "Not Found"}**, byte for byte
   what FastAPI answers for a route that does not exist. Why 404 and not 403: a crafted request learns nothing
   (not even that the feature exists or which cohort would open it), clients already treat 404 as "absent", and a
   403 would invite retries with other credentials. The middleware runs before validation, so malformed bodies
   get the same 404. Clients learn what they may use from `GET /v1/features`, never by probing.
2. `guard_api(module)`: the public functions of an `off` module's `api.py` raise `FeatureUnavailable`
   (403, `{"code": "feature_unavailable", "feature": m}`) when another module calls them. The calling feature is
   already known to the caller, so naming the missing dependency is safe and lets the UI explain it. Export,
   deletion, erasure and revocation functions stay callable (data protection).
3. Event handlers, periodic jobs and side effects of `off` modules are skipped in `core.events`, `agora.worker`
   and `core.sideeffects` (they call `release.handler_allowed` / `job_allowed` / `callable_running`).
"""
from __future__ import annotations

import functools
import importlib
import inspect
import json
import logging
from typing import Any

from fastapi import HTTPException

from . import release

log = logging.getLogger("agora.release")

NOT_FOUND_BODY = json.dumps({"detail": "Not Found"}).encode()
_GUARDED = "__agora_release_guarded__"


class FeatureUnavailable(HTTPException):
    def __init__(self, module: str):
        super().__init__(status_code=403, detail={"code": "feature_unavailable", "feature": module})
        self.module = module


def module_for_path(path: str) -> str | None:
    """`/v1/<module>/...` (tolerating a proxy root path before /v1) -> module name, if it is a module."""
    idx = path.find("/v1/")
    if idx < 0:
        return None
    seg = path[idx + 4:].split("/", 1)[0]
    return seg if seg in release.state().modules else None


RATE_LIMITED = object()  # _principal_for: the caller is over the per-member rate limit


def _principal_for(scope: dict[str, Any]) -> Any | None:
    """Resolve the caller like `get_principal` (same token rules, same database), or None when it would fail.

    The per-member rate limit is counted once per request: `auth._check_user_rate` marks the request's state, and
    Starlette keeps that state in `scope["state"]`, which the route's own `get_principal` sees (review finding 8).
    Any failure, including a failed commit of the session (a first-seen user row), denies with the gate's 404
    instead of escaping as a 500."""
    from starlette.requests import Request

    from .auth import _principal
    from .db import get_db

    headers = dict(scope.get("headers") or [])
    authorization = headers.get(b"authorization", b"").decode("latin-1") or None
    if not authorization:
        return None
    scope.setdefault("state", {})
    app = scope.get("app")
    dep = getattr(app, "dependency_overrides", {}).get(get_db, get_db)
    try:
        gen = dep()
        db = next(gen)
    except Exception:
        log.exception("release gate: could not open a session")
        return None
    principal: Any = None
    try:
        principal = _principal(authorization, db, allow_banned=False, request=Request(scope))
    except Exception as exc:  # noqa: BLE001 - any failure to identify the caller denies (fail closed)
        # Over the per-member limit: answer 429 as every other route does (the limit spans all routes, so this
        # tells nothing about the gated module).
        principal = RATE_LIMITED if getattr(exc, "status_code", None) == 429 else None
    try:
        next(gen)  # commit (a first-seen user row) and close
    except StopIteration:
        pass
    except Exception:
        log.exception("release gate: session commit failed")
        principal = None
    return principal


class ReleaseGateMiddleware:
    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        module = module_for_path(scope.get("path", ""))
        if module is None or release.channel(module) in ("core", "ga"):
            await self.app(scope, receive, send)
            return
        allowed = False
        if release.channel(module) != "off":
            from starlette.concurrency import run_in_threadpool

            principal = await run_in_threadpool(_principal_for, scope)
            if principal is RATE_LIMITED:
                await _too_many(scope, send)
                return
            allowed = release.may_use(module, principal)
        if allowed:
            await self.app(scope, receive, send)
            return
        if _bearer(scope):  # a decoy credential tried on a switched-off feature still trips the alarm
            from starlette.concurrency import run_in_threadpool

            await run_in_threadpool(_tripwire, scope)
        await _deny(scope, send)


def _bearer(scope: dict[str, Any]) -> str:
    raw = dict(scope.get("headers") or []).get(b"authorization", b"").decode("latin-1")
    return raw.split(" ", 1)[1].strip() if raw.lower().startswith("bearer ") else ""


def _tripwire(scope: dict[str, Any]) -> None:
    """Run the honeytoken check (core.auth._tripwire: no-op unless the token is shaped like a decoy)."""
    from starlette.requests import Request

    from .auth import _tripwire as check

    try:
        check(_bearer(scope), Request(scope))
    except Exception:
        log.exception("tripwire check on a gated route failed")


async def _too_many(scope: dict[str, Any], send: Any) -> None:
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1013})
        return
    body = b'{"detail":"too many requests"}'
    await send({"type": "http.response.start", "status": 429,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                            (b"retry-after", b"60")]})
    await send({"type": "http.response.body", "body": body})


async def _deny(scope: dict[str, Any], send: Any) -> None:
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008})
        return
    await send({"type": "http.response.start", "status": 404,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(NOT_FOUND_BODY)).encode())]})
    await send({"type": "http.response.body", "body": NOT_FOUND_BODY})


# ---- api.py guard -----------------------------------------------------------------------------------------------
def _exempt(name: str) -> bool:
    return name.startswith(release.ALWAYS_API_PREFIXES)


def _wrap(module: str, fn: Any) -> Any:
    @functools.wraps(fn)
    def gated(*args: Any, **kwargs: Any) -> Any:
        if not release.is_running(module):
            raise FeatureUnavailable(module)
        return fn(*args, **kwargs)

    setattr(gated, _GUARDED, True)
    return gated


def guard_api(module: str) -> int:
    """Wrap the public functions of `agora.modules.<module>.api` (non-core modules only). Idempotent. Returns how
    many functions are guarded. Callers that look the function up at call time (`api.fn(...)`, the convention)
    get the guarded version."""
    try:
        api = importlib.import_module(f"agora.modules.{module}.api")
    except ModuleNotFoundError:
        return 0
    n = 0
    # Periodic job functions stay as they are: jobs are gated by the worker (release.job_allowed), and agora.jobs
    # holds these very objects.
    job_fns = {id(e[1]) for e in getattr(api, "PERIODIC_JOBS", None) or [] if isinstance(e, tuple | list) and len(e) == 3}
    for name, obj in list(vars(api).items()):
        if id(obj) in job_fns:
            continue
        if name.startswith("_") or not inspect.isfunction(obj) or _exempt(name):
            continue
        if release.module_of(obj) != module:  # imported helpers (sqlalchemy's select, core functions) stay as they are
            continue
        if getattr(obj, _GUARDED, False):
            n += 1
            continue
        setattr(api, name, _wrap(module, obj))
        n += 1
    return n


def guard_all(loaded: list[str]) -> None:
    st = release.state()
    for m in loaded:
        mr = st.modules.get(m)
        if mr is not None and mr.declared != "core":
            try:
                guard_api(m)
            except Exception:
                log.exception("could not guard %s.api", m)
