"""Clean Title: walk a Title's declared provenance and flag licence/consent conflicts for an intended use."""
from __future__ import annotations

import hashlib
import json
from collections import deque
from typing import Any

from sqlalchemy.orm import Session

from agora.core import events
from agora.core.ids import utcnow

from .models import CleanReport

STATEMENT = ("This report covers only what members declared on Agora: the upstream items, licences and consent "
             "records linked to this item. It cannot detect undeclared training data or false declarations. It is "
             "not legal advice, does not say who owns anything, and is not a patent or official copyright "
             "registration; it cannot override the rights of a university, employer or funder.")
MAX_DEPTH = 8
MAX_NODES = 500
CONFLICT_CODES = {"research_only", "non_commercial", "field_of_use", "no_derivatives", "expired", "disputed_upstream"}
WARNING_CODES = {"share_alike", "unknown_properties", "missing_consent_record", "unverified_upstream_claim",
                 "unknown_external_source", "depth_limit_reached", "missing_licence_research"}
MESSAGES = {
    "missing_licence": "No licence is declared for this upstream item.",
    "missing_licence_research": "No licence is declared for this upstream item (research use: check before relying on it).",
    "research_only": "Upstream terms allow research use only; the intended use is commercial or redistribution.",
    "non_commercial": "Upstream terms forbid commercial use (e.g. CC BY-NC).",
    "field_of_use": "Upstream terms limit use to a field of use that does not match the intended field.",
    "no_derivatives": "Upstream terms forbid derivatives.",
    "expired": "Upstream terms expired before the intended use date.",
    "share_alike": "Upstream terms carry a share-alike obligation that may apply to this item.",
    "attribution": "Upstream terms require attribution.",
    "unknown_properties": "Upstream terms are custom text without declared properties; a person must read them.",
    "missing_consent_record": "Upstream dataset has no consent record linked.",
    "unverified_upstream_claim": "Upstream title is asserted, not confirmed by all its listed makers.",
    "disputed_upstream": "Upstream title is under dispute.",
    "unknown_external_source": "External source has no URL or evidence; it cannot be identified.",
    "depth_limit_reached": "The provenance graph is deeper than the checker walks; items beyond were not checked.",
}


def _severity(code: str) -> str:
    if code in CONFLICT_CODES or code == "missing_licence":
        return "conflict"
    return "warning" if code in WARNING_CODES else "info"


def _finding(code: str, edge: dict, depth: int, upstream: dict) -> dict:
    return {"code": code, "severity": _severity(code), "message": MESSAGES.get(code, code), "depth": depth,
            "edge": {"id": edge["id"], "title_id": edge["title_id"], "parent_title_id": edge["parent_title_id"],
                     "external": edge["external"]}, "upstream": upstream}


def evaluate(db: Session, item_id: str, intended_use: dict | str, viewer_id: str | None = None,
             max_depth: int = MAX_DEPTH) -> dict[str, Any]:
    from agora.modules.ipregistry import api as ip

    use = ip.normalize_use(intended_use)
    root = ip.get_title(db, item_id)
    if root is None:
        raise LookupError("title not found")
    findings: list[dict] = []
    upstream_items: list[dict] = []
    seen = {item_id}
    queue: deque[tuple[str, int]] = deque([(item_id, 1)])
    while queue and len(seen) <= MAX_NODES:
        node, depth = queue.popleft()
        for e in ip.provenance(db, node):
            if depth > max_depth:
                findings.append(_finding("depth_limit_reached", e, depth, {}))
                continue
            if e["parent_title_id"]:
                pid = e["parent_title_id"]
                parent = ip.get_title(db, pid)
                if parent is None:
                    continue
                visible = viewer_id is None or ip.get_title(db, pid, viewer_id) is not None
                up = {"title_id": pid, "item_kind": parent["item_kind"],
                      "title": parent["title"] if visible else "(private upstream item)",
                      "status": parent["status"], "licence": (parent["terms"] or {}).get("licence_key")}
                codes = ip.terms_conflicts(parent["terms"], use)
                if parent["status"] == "asserted":
                    codes.append("unverified_upstream_claim")
                elif parent["status"] == "disputed":
                    codes.append("disputed_upstream")
                kind = parent["item_kind"]
                if pid not in seen:
                    seen.add(pid)
                    queue.append((pid, depth + 1))
            else:
                ext = e["external"] or {}
                kind = ext.get("kind") or "dataset"
                terms = {"properties": ip.licence_properties(e["licence"])} if e["licence"] else None
                up = {"external": ext, "item_kind": kind, "licence": e["licence"]}
                codes = ip.terms_conflicts(terms, use)
                if not ext.get("url") and not e["evidence"]:
                    codes.append("unknown_external_source")
            if kind == "dataset" and not e["consent_ref"]:
                codes.append("missing_consent_record")
            if "missing_licence" in codes and use["purpose"] == "research":
                codes = ["missing_licence_research" if c == "missing_licence" else c for c in codes]
            upstream_items.append({**up, "edge_id": e["id"], "depth": depth})
            findings += [_finding(c, e, depth, up) for c in codes]
    sev = {f["severity"] for f in findings}
    status = "conflicts" if "conflict" in sev else ("warnings" if "warning" in sev else "clean")
    return {"format": "agora-clean-title/v1", "item_id": item_id, "item_title": root["title"],
            "item_kind": root["item_kind"], "intended_use": use, "status": status, "findings": findings,
            "upstream": upstream_items, "checked_at": utcnow().isoformat(), "max_depth": max_depth,
            "statement": STATEMENT}


def check(db: Session, item_id: str, intended_use: dict | str, actor_id: str | None = None,
          deal_id: str | None = None, viewer_id: str | None = None) -> CleanReport:
    report = evaluate(db, item_id, intended_use, viewer_id)
    canon = json.dumps(report, sort_keys=True, default=str).encode()
    sha = hashlib.sha256(canon).hexdigest()
    row = CleanReport(title_id=item_id, requested_by=actor_id, intended_use=report["intended_use"],
                      status=report["status"], report=report, report_sha256=sha, deal_id=deal_id)
    db.add(row)
    db.flush()
    try:
        from agora.modules.seal import api as seal_api

        row.seal_id = seal_api.seal_hash(db, actor_id or "system", sha, "clean_title_report",
                                         {"cleantitle_report_id": row.id})["seal_id"]
    except ImportError:
        row.seal_id = None
    db.flush()
    events.publish(db, "cleantitle.checked", {"report_id": row.id, "title_id": item_id, "status": row.status,
                                              "deal_id": deal_id})
    return row


def attach_to_deal(db: Session, row: CleanReport, deal_id: str) -> CleanReport:
    row.deal_id = deal_id
    db.flush()
    events.publish(db, "cleantitle.report_attached", {"report_id": row.id, "deal_id": deal_id, "status": row.status,
                                                      "seal_id": row.seal_id})
    return row


def to_dict(row: CleanReport) -> dict:
    return {**row.report, "report_id": row.id, "report_sha256": row.report_sha256, "seal_id": row.seal_id,
            "deal_id": row.deal_id, "requested_by": row.requested_by}
