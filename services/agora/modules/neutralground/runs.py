"""Neutral Ground run step: stage inputs (checked against the sealed manifest), run a sealed job, hold its outputs
as 2-of-2 export requests, and hand out an output's bytes only after both groups signed."""
from __future__ import annotations

import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound

from . import service
from .guards import refuse_if_paused
from .models import ExportRequest, GroundRun, GroundSession, ManifestItem
from .provider import RunnableGround, get_provider

MAX_COMMAND_ARGS = 64
MAX_ARG_LEN = 4096


def _runnable() -> RunnableGround:
    p = get_provider()
    if not all(hasattr(p, m) for m in ("stage", "run", "read_output")):
        raise Conflict("this Neutral Ground provider cannot run jobs")
    return p  # type: ignore[return-value]


def slot_of(s: GroundSession, group_id: str) -> str:
    return "a" if group_id == s.group_a_id else "b"


def stage_input(db: Session, session_id: str, group_id: str, user_id: str, name: str, data: bytes) -> dict:
    """A member of `group_id` uploads the bytes of an item it already listed in the manifest. The bytes must hash
    to the sealed sha256; they go to the ground (read-only mount `/in/a` or `/in/b`), never into Agora's DB."""
    s = service.get_session(db, session_id)
    if service.side_of(db, s, user_id) != group_id:
        raise Forbidden("you can only load material for your own group")
    refuse_if_paused(db, "execution")
    service._require_open(db, s)
    if not s.provider_ref:
        raise Conflict("ground not provisioned")
    sha = hashlib.sha256(data).hexdigest()
    item = db.execute(select(ManifestItem).where(
        ManifestItem.session_id == s.id, ManifestItem.group_id == group_id, ManifestItem.name == name,
        ManifestItem.sha256 == sha)).scalars().first()
    if item is None:
        raise BadRequest("content does not match a sealed manifest item of your group (same name and sha256)")
    ground = _runnable()
    try:
        info = ground.stage(s.provider_ref, slot_of(s, group_id), name, data)
    except Exception as exc:  # provider errors are input problems or ground state, never a 500
        raise BadRequest(f"could not stage input: {exc}") from exc
    service.audit(db, s.id, user_id, "input_staged", {"group_id": group_id, "count": 1})
    return {"slot": slot_of(s, group_id), "sha256": info["sha256"], "size": info["size"]}


def run_job(db: Session, session_id: str, user_id: str, command: list[str], summary: str = "",
            timeout_s: int | None = None) -> GroundRun:
    """A human admin of either group runs `command` on the ground. Each output file becomes a pending export
    request; nothing is readable until an admin of EACH group signs it."""
    s = service.get_session(db, session_id)
    side = service.side_of(db, s, user_id)
    service.require_human_user(db, user_id)
    if not service._admin_of(db, side, user_id):
        raise Forbidden("group admins only")
    refuse_if_paused(db, "execution")
    service._require_open(db, s)
    if not command or len(command) > MAX_COMMAND_ARGS or any(
            not isinstance(c, str) or not c or len(c) > MAX_ARG_LEN for c in command):
        raise BadRequest(f"command: 1..{MAX_COMMAND_ARGS} non-empty strings")
    provider = _runnable()
    r = GroundRun(session_id=s.id, requested_by=user_id, command=list(command), summary=summary[:2000],
                  status="running", info={}, outputs=[])
    db.add(r)
    db.flush()
    cmd_sha = hashlib.sha256("\x00".join(command).encode()).hexdigest()
    # The job may see only material listed in the sealed manifests (checked by the ground before it runs).
    allowed: dict[str, list[str]] = {"a": [], "b": []}
    for it in db.execute(select(ManifestItem).where(ManifestItem.session_id == s.id)).scalars():
        allowed[slot_of(s, it.group_id)].append(it.sha256)
    try:
        res = provider.run(s.provider_ref, r.id, list(command), timeout_s, inputs=allowed, inputs_exact=False)
    except Exception as exc:  # noqa: BLE001 - a broken run is recorded, not a 500
        r.status = "error"
        r.info = {"error": type(exc).__name__}
        service.audit(db, s.id, user_id, "run", {"run_id": r.id, "status": "error", "command_sha256": cmd_sha})
        db.flush()
        return r
    r.status, r.exit_code, r.duration_ms = res["status"], res.get("exit_code"), res.get("duration_ms")
    r.info = {k: res[k] for k in ("image", "container", "limits") if k in res}
    outs = []
    for o in res.get("outputs", []):
        e = service.request_export(db, s.id, user_id, f"run-{r.id}/{o['name']}", o["sha256"],
                                   summary or f"Output of Neutral Ground run {r.id}")
        outs.append({**o, "export_id": e.id})
    r.outputs = outs
    service.audit(db, s.id, user_id, "run", {"run_id": r.id, "status": r.status, "outputs": len(outs),
                                             "command_sha256": cmd_sha})
    db.flush()
    return r


def list_runs(db: Session, session_id: str) -> list[GroundRun]:
    return list(db.execute(select(GroundRun).where(GroundRun.session_id == session_id)
                           .order_by(GroundRun.created_at)).scalars())


def released_output(db: Session, export_id: str, user_id: str) -> tuple[str, bytes]:
    """(name, bytes) of a run output, only once its export is released and while the ground still exists."""
    e = db.get(ExportRequest, export_id)
    if e is None:
        raise NotFound("export not found")
    s = service.get_session(db, e.session_id)
    service.side_of(db, s, user_id)
    if e.status != "released":
        raise Conflict("export is not released (both groups must sign)")
    refuse_if_paused(db, "exports")
    for r in list_runs(db, s.id):
        for o in r.outputs or []:
            if o.get("export_id") == e.id:
                if s.status != "open" or not s.provider_ref:
                    raise Conflict(f"session is {s.status}; the output is gone")
                data = _runnable().read_output(s.provider_ref, r.id, o["name"])
                if hashlib.sha256(data).hexdigest() != e.sha256:
                    raise Conflict("held output does not match the released hash")
                service.audit(db, s.id, user_id, "output_read", {"export_id": e.id})
                return o["name"], data
    raise NotFound("this export is not a run output")


def run_dict(r: GroundRun) -> dict:
    return {"run_id": r.id, "session_id": r.session_id, "requested_by": r.requested_by, "command": r.command,
            "summary": r.summary, "status": r.status, "exit_code": r.exit_code, "duration_ms": r.duration_ms,
            "info": r.info or {}, "outputs": r.outputs or [], "created_at": service._iso(r.created_at)}
