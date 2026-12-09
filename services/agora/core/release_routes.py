"""Release routes: `GET /v1/features` (what the caller may use; clients build navigation from it) and
`GET /v1/admin/release` (staff release manifest: Kimi Phase 0 exit gate, M11)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.orm import Session

from . import release
from .auth import Principal, _principal, require_admin
from .db import get_db

router = APIRouter(tags=["meta"])


def _optional_principal(request: Request, authorization: str | None = Header(default=None),
                        db: Session = Depends(get_db)) -> Principal | None:
    if not authorization:
        return None
    try:
        return _principal(authorization, db, allow_banned=False, request=request)
    except Exception:  # noqa: BLE001 - an invalid token sees only what anyone may use
        return None


@router.get("/v1/features")
def features(p: Principal | None = Depends(_optional_principal)) -> dict[str, Any]:
    """Modules the caller may use, with their channel (core | ga | beta | alpha | labs). Anonymous callers and
    members outside every cohort see core and ga only. Nothing else is revealed (no off modules, no cohorts)."""
    return {"modules": release.usable_modules(p), "staff": bool(p and release.is_staff(p))}


@router.get("/v1/admin/release")
def release_manifest(request: Request, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    st = release.state()
    modes = release.provider_modes()
    from agora.core.config import get_settings

    failed = {}
    try:
        from agora.main import FAILED_MODULES

        failed = dict(FAILED_MODULES)
    except ImportError:
        pass
    return {
        "commit_sha": release.release_sha(),
        "env": get_settings().env,
        "manifest": st.manifest_path,
        "mode": st.mode,
        "payments_activated": st.payments_activated,
        "modules": [{"name": m.name, "channel": m.channel, "declared": m.declared, "source": m.source,
                     "reason": m.reason, "running": m.running, "money": m.money, "disposition": m.disposition,
                     "requires": list(m.requires),
                     "providers": {k: modes.get(k, "unknown") for k in m.providers}}
                    for m in st.modules.values()],
        "enabled": sorted(n for n, m in st.modules.items() if m.running),
        "providers": modes,
        "idle_providers": sorted(release.idle_provider_keys()),
        "cohort_sizes": {c: len(ids) for c, ids in st.cohorts.items()},
        "known_blockers": release.blockers(),
        "problems": list(st.problems),
        "warnings": list(st.warnings),
        "failed_modules": failed,
        "mounted": list(getattr(request.app.state, "modules", [])),
    }
