"""Functions other modules may call (Score, Look Then Pay, Blind Validation, escrow). See README.md.

All functions check membership/roles themselves and raise agora.core.errors HTTP exceptions
(NotFound 404 for outsiders, Forbidden 403, Conflict 409 on wrong state, BadRequest 400).
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from . import service


def open_session(db: Session, group_a_id: str, group_b_id: str, opened_by: str, purpose: str,
                 meta: dict | None = None) -> dict:
    """Group A's admin (human) proposes a session to group B. Status "proposed" until B's admin accepts."""
    s = service.open_session(db, group_a_id, group_b_id, opened_by, purpose, meta)
    return service.to_dict(db, s, viewer_group=group_a_id)


def accept_session(db: Session, session_id: str, user_id: str) -> dict:
    """Group B's admin (human) accepts; the ground is provisioned and the expiry timer starts."""
    s = service.accept_session(db, session_id, user_id)
    return service.to_dict(db, s, viewer_group=s.group_b_id)


def session_status(db: Session, session_id: str) -> dict:
    """State, expiry, per-group manifest counts (never the other side's names/hashes), exports, wipe seal."""
    return service.to_dict(db, service.get_session(db, session_id))


def submit_manifest(db: Session, session_id: str, group_id: str, user_id: str, items: list[dict]) -> dict:
    """A member of `group_id` registers what it loaded: items [{"name", "sha256"}], each hash sealed."""
    service.submit_manifest(db, session_id, group_id, user_id, items)
    return service.to_dict(db, service.get_session(db, session_id), viewer_group=group_id)


def request_export(db: Session, session_id: str, requested_by: str, artifact_name: str, sha256: str,
                   summary: str) -> dict:
    """Queue an outbound artifact. It leaves only after an admin of EACH group signs (2-of-2)."""
    return service.export_dict(service.request_export(db, session_id, requested_by, artifact_name, sha256, summary))


def sign_export(db: Session, export_id: str, user_id: str) -> dict:
    """A human admin signs for their group. On the second group's signature status -> "released" and the
    artifact hash is sealed (`seal_id`); event `neutralground.export_released` is published."""
    return service.export_dict(service.sign_export(db, export_id, user_id))


def wipe(db: Session, session_id: str, user_id: str) -> dict:
    """Either group's human admin wipes the ground now. Writes a sealed wipe record (`wipe_seal_id`)."""
    return service.to_dict(db, service.wipe(db, session_id, user_id))


def expire_due(db: Session, now: datetime | None = None) -> int:
    """Job: wipe every open session past its expiry (worker/cron). Returns how many were wiped."""
    return service.expire_due(db, now)


def sweep_stale_grounds(db: Session) -> int:
    """Job: delete one-shot ground directories left behind by a crashed process (local container provider only;
    the remote execution worker sweeps its own at startup)."""
    from .config import ng_settings
    from .provider import get_provider

    sweep = getattr(get_provider(), "sweep_stale", None)
    return int(sweep(ng_settings().oneshot_max_age_s)) if sweep else 0


PERIODIC_JOBS = [("neutralground.expire_due", expire_due, 900),
                 ("neutralground.sweep_stale_grounds", sweep_stale_grounds, 1800)]


def export_is_released(db: Session, export_id: str) -> bool:
    from .models import ExportRequest

    e = db.get(ExportRequest, export_id)
    return bool(e and e.status == "released")


def stage_input(db: Session, session_id: str, group_id: str, user_id: str, name: str, data: bytes) -> dict:
    """Upload the bytes of a manifest item (must match its sealed sha256) to the ground, mounted read-only at
    /in/a (group A) or /in/b (group B). Returns {slot, sha256, size}."""
    from . import runs

    return runs.stage_input(db, session_id, group_id, user_id, name, data)


def run_job(db: Session, session_id: str, user_id: str, command: list[str], summary: str = "",
            timeout_s: int | None = None) -> dict:
    """Human admin of either group runs `command` sealed on the ground. Returns the run dict; each output is
    listed as {name, sha256, size, export_id} and is held as a pending 2-of-2 export (bytes never returned here)."""
    from . import runs

    return runs.run_dict(runs.run_job(db, session_id, user_id, command, summary, timeout_s))


def list_runs(db: Session, session_id: str) -> list[dict]:
    from . import runs

    return [runs.run_dict(r) for r in runs.list_runs(db, session_id)]


def released_output(db: Session, export_id: str, user_id: str) -> tuple[str, bytes]:
    """(name, bytes) of a run output after both groups signed its export, while the ground exists."""
    from . import runs

    return runs.released_output(db, export_id, user_id)


def sealed_job(inputs: dict[str, dict[str, bytes]], command: list[str], *, purpose: str,
               timeout_s: int | None = None, output_files: list[str] | None = None,
               db: Session | None = None) -> dict:
    """One-shot sealed run on the configured provider for a module whose own control plane is the release gate
    (referee, travelinganalysis, lookthenpay): provision, stage inputs read-only at /in/a and /in/b, run once,
    read /out, destroy. Returns {status, exit_code, duration_ms, outputs: {name: bytes}, provider, attested, image,
    limits, destroyed, evidence}. The bytes go to the caller's code only; it must gate them before any user sees them.
    `output_files` restricts which /out files may exist (others => status "output_rejected"); the "execution" kill
    switch refuses with 503 (pass `db` when you have a session)."""
    from . import oneshot

    return oneshot.sealed_job(inputs, command, purpose=purpose, timeout_s=timeout_s, output_files=output_files, db=db)


__all__ = [
    "accept_session",
    "expire_due",
    "export_is_released",
    "list_runs",
    "open_session",
    "released_output",
    "request_export",
    "run_job",
    "sealed_job",
    "session_status",
    "sign_export",
    "stage_input",
    "submit_manifest",
    "wipe",
]
