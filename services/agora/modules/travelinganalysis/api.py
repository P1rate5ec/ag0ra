"""Functions other modules may call. See README.md. Errors are agora.core.errors HTTP exceptions."""
from __future__ import annotations

from sqlalchemy.orm import Session

from . import policy, service


def submit_package(db: Session, requester_id: str, owner_group_id: str, title: str, code_sha256: str,
                   manifest: dict, data_ref: str = "", description: str = "") -> dict:
    """Seal and submit an analysis package for another group's data. Status "submitted"."""
    p = service.submit(db, requester_id, owner_group_id, title, code_sha256, manifest, data_ref, description)
    return service.package_dict(db, p, "requester")


def package_status(db: Session, package_id: str) -> dict:
    """Status without unreleased rows (requester view)."""
    return service.package_dict(db, service.get_package(db, package_id), "requester")


def released_result(db: Session, package_id: str) -> dict | None:
    """The released results table {"columns", "rows", "sha256", "seal_id"} or None."""
    p = service.get_package(db, package_id)
    for r in service.results_of(db, p):
        if r.status == "released":
            return {"columns": r.columns, "rows": r.rows, "sha256": r.sha256, "seal_id": r.seal_id}
    return None


def validate_manifest(manifest: dict) -> tuple[dict, list[str]]:
    return policy.validate_manifest(manifest)


__all__ = ["package_status", "released_result", "submit_package", "validate_manifest"]
