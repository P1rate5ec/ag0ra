"""App factory. Every package under agora.modules is discovered automatically:

- `models.py`   is imported so its tables are registered
- `handlers.py` is imported so its event subscriptions are registered
- `router.py`   must expose `router` (an APIRouter with its own prefix and tags); it is mounted under /v1
"""
from __future__ import annotations

import importlib
import logging
import os
import pkgutil
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

import agora.modules
from agora.core import models as _core_models  # noqa: F401
from agora.core.config import get_settings
from agora.core.db import init_db

log = logging.getLogger("agora")


def discover_modules() -> list[str]:
    return sorted(m.name for m in pkgutil.iter_modules(agora.modules.__path__) if m.ispkg)


def _try_import(name: str):
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name == name:
            return None
        raise


FAILED_MODULES: dict[str, str] = {}


def load_modules(app: FastAPI | None = None) -> list[str]:
    """Import every module. A module that fails to import is logged and skipped (recorded in FAILED_MODULES,
    shown by /healthz and failing /readyz) so one half-written module cannot take the whole app down.
    Set AGORA_STRICT_MODULES=1 to raise instead. In production strict loading is mandatory (a failed import crashes
    startup rather than silently running without, say, moderation)."""
    strict = os.environ.get("AGORA_STRICT_MODULES") == "1" or get_settings().is_production
    loaded = []
    for mod in discover_modules():
        base = f"agora.modules.{mod}"
        try:
            _try_import(f"{base}.models")
            _try_import(f"{base}.handlers")
            router_mod = _try_import(f"{base}.router")
        except Exception as exc:
            if strict:
                raise
            FAILED_MODULES[mod] = f"{type(exc).__name__}: {str(exc)[:200]}"
            log.error("module %s failed to import and is disabled: %s", mod, FAILED_MODULES[mod])
            continue
        FAILED_MODULES.pop(mod, None)
        if app is not None and router_mod is not None and hasattr(router_mod, "router"):
            app.include_router(router_mod.router, prefix="/v1")
        loaded.append(mod)
    return loaded


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    problems = settings.problems()
    if problems:  # e.g. dev_auth or the default webhook secret in production: refuse to start
        raise RuntimeError("unsafe settings: " + "; ".join(problems))
    docs = settings.docs_enabled
    app = FastAPI(title="Agora API", version="0.1.0", lifespan=lifespan, docs_url="/docs" if docs else None,
                  redoc_url="/redoc" if docs else None, openapi_url="/openapi.json" if docs else None)
    app.state.modules = load_modules(app)
    from agora.core.http import install_middleware

    install_middleware(app, settings)

    @app.get("/healthz", tags=["meta"])
    def healthz():
        return {"status": "ok"}  # public: no environment or module details (see /v1/admin/health)

    from agora.core.auth import Principal, require_admin

    @app.get("/v1/admin/health", tags=["meta"])
    def admin_health(_: Principal = Depends(require_admin)):
        return {"status": "ok", "env": get_settings().env, "modules": app.state.modules, "failed_modules": FAILED_MODULES}

    @app.get("/readyz", tags=["meta"])
    def readyz():
        from fastapi.responses import JSONResponse
        from sqlalchemy import text

        from agora.core.db import get_engine

        checks: dict[str, str] = {}
        try:
            with get_engine().connect() as conn:
                conn.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception as exc:  # noqa: BLE001
            checks["database"] = f"error: {type(exc).__name__}"
        checks["modules"] = "ok" if not FAILED_MODULES else "failed"  # names stay in the logs and /v1/admin/health
        ready = all(v == "ok" for v in checks.values())
        return JSONResponse(status_code=200 if ready else 503, content={"ready": ready, "checks": checks})

    return app


def __getattr__(name: str) -> FastAPI:
    """`agora.main:app` is built on first access (PEP 562), not at import: the worker imports this module for
    `load_modules` and applies its own start check (worker.start_problems), so importing must not run the API's
    production refusal (found 2026-12-06: `--only @exec` workers could never start in production)."""
    if name == "app":
        built = create_app()
        globals()["app"] = built
        return built
    raise AttributeError(name)
