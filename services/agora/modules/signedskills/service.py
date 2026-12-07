from __future__ import annotations

import contextlib
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.models import User

from . import crypto, runner
from .models import SSInstall, SSKey, SSRevocation, SSSignature, SSSkill, SSVersion

STATEMENT = ("A signature shows who vouches for this exact text and that it passed the listed tests in a locked room. "
             "It is not a guarantee of safety. Skill text is untrusted configuration and never widens an agent's permissions.")


def expert_evidence(db: Session, user_id: str) -> dict[str, Any]:
    """Field evidence for 'verified expert': papers (works_for) and persona badges. Degrades to none."""
    papers, badges = 0, []
    with contextlib.suppress(Exception):
        from agora.modules.integrations import api as integ

        papers = len(integ.works_for(db, user_id))
    with contextlib.suppress(Exception):
        from agora.modules.profile import api as prof

        badges = list((prof.persona_for(db, user_id) or {}).get("badges") or [])
    return {"papers": papers, "badges": badges, "verified": papers > 0 or bool(badges)}


def require_expert(db: Session, user_id: str) -> dict[str, Any]:
    ev = expert_evidence(db, user_id)
    if not ev["verified"]:
        raise Forbidden("verified field evidence (published works or a verified badge) is required")
    return ev


def set_key(db: Session, user_id: str, public_key: str) -> SSKey:
    if not crypto.valid_public_key(public_key):
        raise BadRequest("public_key must be the base64 of a 32-byte Ed25519 public key")
    row = db.execute(select(SSKey).where(SSKey.user_id == user_id)).scalar_one_or_none()
    if row is None:
        row = SSKey(user_id=user_id, public_key=public_key)
        db.add(row)
    else:
        row.public_key = public_key
    db.flush()
    return row


def get_key(db: Session, user_id: str) -> SSKey | None:
    return db.execute(select(SSKey).where(SSKey.user_id == user_id)).scalar_one_or_none()


def _validate_package(pkg: dict[str, Any]) -> dict[str, Any]:
    content = {
        "name": str(pkg.get("name", "")).strip()[:120],
        "description": str(pkg.get("description", ""))[:2000],
        "instructions": str(pkg.get("instructions", ""))[:20000],
        "tools": pkg.get("tools") or [],
        "tests": pkg.get("tests") or [],
    }
    if not content["name"] or not content["instructions"]:
        raise BadRequest("name and instructions are required")
    if not isinstance(content["tools"], list) or not isinstance(content["tests"], list) or not content["tests"]:
        raise BadRequest("tools must be a list and at least one test case is required")
    for t in content["tests"]:
        if not isinstance(t, dict) or not t.get("input") or not isinstance(t.get("expect", {}), dict):
            raise BadRequest("each test needs an input and an expect object")
    return content


def create_version(db: Session, author_id: str, pkg: dict[str, Any], skill_id: str | None = None) -> SSVersion:
    require_expert(db, author_id)
    content = _validate_package(pkg)
    if skill_id:
        skill = db.get(SSSkill, skill_id)
        if skill is None or skill.author_id != author_id:
            raise NotFound("skill not found")
    else:
        skill = SSSkill(author_id=author_id, name=content["name"])
        db.add(skill)
        db.flush()
    n = db.execute(select(func.max(SSVersion.version)).where(SSVersion.skill_id == skill.id)).scalar() or 0
    content["version"] = n + 1
    content["skill_id"] = skill.id
    v = SSVersion(skill_id=skill.id, version=n + 1, description=content["description"], content=content,
                  sha256=crypto.sha256_hex(content), scan=crypto.scan(content))
    db.add(v)
    db.flush()
    return v


def get_version(db: Session, version_id: str) -> SSVersion:
    v = db.get(SSVersion, version_id)
    if v is None:
        raise NotFound("version not found")
    return v


def signatures(db: Session, version_id: str) -> list[SSSignature]:
    return list(db.execute(select(SSSignature).where(SSSignature.version_id == version_id)
                           .order_by(SSSignature.created_at)).scalars())


def _add_signature(db: Session, v: SSVersion, user_id: str, kind: str, sig: str) -> SSSignature:
    if v.status == "revoked":
        raise Conflict("version is revoked")
    key = get_key(db, user_id)
    if key is None:
        raise BadRequest("register a public key first (PUT /v1/signedskills/keys/me)")
    if not crypto.verify(key.public_key, sig, v.sha256):
        raise BadRequest("signature does not verify against your registered key for this exact version")
    existing = db.execute(select(SSSignature).where(SSSignature.version_id == v.id, SSSignature.signer_id == user_id,
                                                    SSSignature.kind == kind)).scalar_one_or_none()
    if existing:
        raise Conflict("already signed")
    row = SSSignature(version_id=v.id, signer_id=user_id, kind=kind, signature=sig, public_key=key.public_key)
    db.add(row)
    db.flush()
    return row


def author_sign(db: Session, user_id: str, version_id: str, sig: str) -> SSVersion:
    v = get_version(db, version_id)
    if db.get(SSSkill, v.skill_id).author_id != user_id:  # type: ignore[union-attr]
        raise Forbidden("only the author signs as author")
    require_expert(db, user_id)
    _add_signature(db, v, user_id, "author", sig)
    maybe_publish(db, v)
    return v


def endorse(db: Session, user_id: str, version_id: str, sig: str) -> SSVersion:
    v = get_version(db, version_id)
    if db.get(SSSkill, v.skill_id).author_id == user_id:  # type: ignore[union-attr]
        raise Forbidden("authors cannot endorse their own skill")
    if v.status != "published":
        raise Conflict("only published versions can be endorsed")
    require_expert(db, user_id)
    _add_signature(db, v, user_id, "endorse", sig)
    return v


def run_tests(db: Session, user_id: str, version_id: str) -> SSVersion:
    v = get_version(db, version_id)
    if db.get(SSSkill, v.skill_id).author_id != user_id:  # type: ignore[union-attr]
        raise Forbidden("only the author runs the tests")
    if v.status == "revoked":
        raise Conflict("version is revoked")
    res = runner.run_tests(db, user_id, v.content)
    v.test_results, v.tests_passed = res, res["all_passed"]
    db.flush()
    maybe_publish(db, v)
    return v


def maybe_publish(db: Session, v: SSVersion) -> None:
    """Agora countersigns once: author signed, tests all passed, scan clean."""
    if v.status != "draft" or not v.tests_passed or not v.scan.get("clean"):
        return
    skill = db.get(SSSkill, v.skill_id)
    if not any(s.kind == "author" and s.signer_id == skill.author_id for s in signatures(db, v.id)):  # type: ignore[union-attr]
        return
    sig, pub = crypto.countersign(v.sha256)
    db.add(SSSignature(version_id=v.id, signer_id="agora", kind="agora", signature=sig, public_key=pub))
    v.status = "published"
    db.flush()
    events.publish(db, "signedskills.published", {"version_id": v.id, "skill_id": v.skill_id})


def verify_version(db: Session, v: SSVersion) -> dict[str, Any]:
    """Re-verify everything now: hash matches content, author + Agora signatures verify, not revoked, scan clean."""
    sigs = signatures(db, v.id)
    skill = db.get(SSSkill, v.skill_id)
    hash_ok = crypto.sha256_hex(v.content) == v.sha256
    author_ok = any(s.kind == "author" and s.signer_id == skill.author_id  # type: ignore[union-attr]
                    and crypto.verify(s.public_key, s.signature, v.sha256) for s in sigs)
    agora_ok = any(s.kind == "agora" and crypto.verify(s.public_key, s.signature, v.sha256)
                   and s.public_key == crypto.server_public_key() for s in sigs)
    revoked = v.status == "revoked" or db.execute(select(SSRevocation).where(SSRevocation.version_id == v.id)).first() is not None
    ok = hash_ok and author_ok and agora_ok and not revoked and bool(v.scan.get("clean")) and v.tests_passed
    return {"ok": ok, "hash_ok": hash_ok, "author_signature_ok": author_ok, "agora_countersignature_ok": agora_ok,
            "revoked": revoked, "scan_clean": bool(v.scan.get("clean")), "tests_passed": v.tests_passed}


def revoke(db: Session, user_id: str, is_admin: bool, version_id: str, reason: str) -> SSVersion:
    v = get_version(db, version_id)
    if not is_admin and db.get(SSSkill, v.skill_id).author_id != user_id:  # type: ignore[union-attr]
        raise Forbidden("only the author or an admin can revoke")
    if v.status != "revoked":
        v.status = "revoked"
        db.add(SSRevocation(version_id=v.id, revoked_by=user_id, reason=reason[:1000]))
        for i in db.execute(select(SSInstall).where(SSInstall.version_id == v.id, SSInstall.active.is_(True))).scalars():
            i.active = False
        db.flush()
        events.publish(db, "signedskills.revoked", {"version_id": v.id})
    return v


def _check_target(db: Session, user_id: str, kind: str, target_id: str) -> None:
    if kind == "group":
        groups.require_group_admin(db, target_id, user_id)
    elif kind == "personal":
        if target_id != user_id:
            agent = db.get(User, target_id)
            if agent is None or not agent.is_agent or agent.owner_user_id != user_id:
                raise Forbidden("not your agent")
    else:
        raise BadRequest("target_kind must be group or personal")


def install(db: Session, user_id: str, version_id: str, kind: str, target_id: str) -> dict[str, Any]:
    v = get_version(db, version_id)
    _check_target(db, user_id, kind, target_id)
    check = verify_version(db, v)
    if not check["ok"]:
        raise Conflict(f"signature verification failed: {check}")
    row = db.execute(select(SSInstall).where(SSInstall.version_id == v.id, SSInstall.target_kind == kind,
                                             SSInstall.target_id == target_id)).scalar_one_or_none()
    if row is None:
        row = SSInstall(version_id=v.id, target_kind=kind, target_id=target_id, installed_by=user_id)
        db.add(row)
    row.active = True
    db.flush()
    requested = v.scan.get("requested_scopes", [])
    if kind == "personal" and target_id != user_id:  # an agent: record the signed, tested skill on its passport
        with contextlib.suppress(Exception):
            from agora.modules.passport import api as passport

            passport.record_test(db, target_id, "signed_skill", f"{v.content['name']} v{v.version}", "installed_verified",
                                 evidence_ref=v.sha256)
    return {"install_id": row.id, "version_id": v.id, "granted_scopes": [], "requested_scopes_ignored": requested,
            "statement": STATEMENT}


def uninstall(db: Session, user_id: str, install_id: str) -> None:
    row = db.get(SSInstall, install_id)
    if row is None:
        raise NotFound()
    _check_target(db, user_id, row.target_kind, row.target_id)
    row.active = False
    db.flush()


def installed_for(db: Session, kind: str, target_id: str) -> list[dict[str, Any]]:
    out = []
    for i in db.execute(select(SSInstall).where(SSInstall.target_kind == kind, SSInstall.target_id == target_id,
                                                SSInstall.active.is_(True))).scalars():
        v = db.get(SSVersion, i.version_id)
        if v is None or not verify_version(db, v)["ok"]:
            continue
        out.append({"install_id": i.id, "skill_id": v.skill_id, "version_id": v.id, "name": v.content["name"], "version": v.version,
                    "sha256": v.sha256, "instructions": v.content["instructions"], "untrusted_configuration": True,
                    "allowed_tools": [], "granted_scopes": []})
    return out


def view(db: Session, v: SSVersion, full: bool = True) -> dict[str, Any]:
    skill = db.get(SSSkill, v.skill_id)
    sigs = signatures(db, v.id)
    installs = db.execute(select(func.count()).select_from(SSInstall).where(SSInstall.version_id == v.id,
                                                                            SSInstall.active.is_(True))).scalar()
    out: dict[str, Any] = {
        "version_id": v.id, "skill_id": v.skill_id, "name": skill.name, "version": v.version,  # type: ignore[union-attr]
        "description": v.description, "status": v.status, "sha256": v.sha256, "scan": v.scan,
        "tests": {"passed": (v.test_results or {}).get("passed"), "total": (v.test_results or {}).get("total")},
        "signers": [{"signer_id": s.signer_id, "kind": s.kind, "public_key": s.public_key} for s in sigs],
        "installs": installs, "statement": STATEMENT,
    }
    if full:
        out["content"] = v.content
        out["test_results"] = v.test_results
        out["sign_message_b64"] = __import__("base64").b64encode(crypto.sign_message(v.sha256)).decode()
    return out


def search(db: Session, q: str | None, limit: int = 50) -> list[dict[str, Any]]:
    stmt = select(SSVersion).where(SSVersion.status == "published").order_by(SSVersion.created_at.desc()).limit(limit)
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(or_(func.lower(SSVersion.description).like(like),
                              SSVersion.skill_id.in_(select(SSSkill.id).where(func.lower(SSSkill.name).like(like)))))
    return [view(db, v, full=False) for v in db.execute(stmt).scalars()]
