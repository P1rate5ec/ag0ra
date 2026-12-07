"""Replays every web registry LIST section (web/src/lib/__tests__/fixtures/registry-lists.json, written by
web/src/lib/__tests__/contract.test.ts): seed a row, GET the list and check that the web would show a real title
(FeatureScreen `pick(item, titleKeys)`: not empty, not "Untitled", not the raw id) and that every meta key exists.
Review 736d350 round 2 finding 20: 22 sections rendered "Untitled" or hex ids."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests.webcontract.test_item_actions import SEEDS, make_world, seeded_items
from tests.webcontract.test_registry_replay import FLAGS

FIXTURE = Path(__file__).resolve().parents[3] / "web/src/lib/__tests__/fixtures/registry-lists.json"
LISTS: list[dict[str, Any]] = json.loads(FIXTURE.read_text()) if FIXTURE.exists() else []


def _fmt(v: Any) -> str:
    if v is None or v == "":
        return ""
    if isinstance(v, list):
        return ", ".join(_fmt(x) for x in v)
    return json.dumps(v) if isinstance(v, dict) else str(v)


def title_of(item: dict[str, Any], keys: list[str] | None) -> tuple[str, str]:
    """(text, key it came from), as FeatureScreen `pick` renders it."""
    for k in keys or ["title", "name", "id"]:
        if _fmt(item.get(k)):
            return _fmt(item.get(k)), k
    return (_fmt(item.get("id")), "id") if _fmt(item.get("id")) else ("Untitled", "")


def _favor_loop(db, client, w) -> None:
    from agora.modules.favorloops.models import FLItem, FLLeg, FLLoop, FLMember

    me, u2 = w["me"].id, w["u2"].id
    offer = FLItem(user_id=me, kind="offer", title="Review a grant draft")
    need = FLItem(user_id=u2, kind="need", title="Review a grant draft")
    loop = FLLoop(size=2)
    db.add_all([offer, need, loop])
    db.flush()
    db.add_all([FLMember(loop_id=loop.id, user_id=me), FLMember(loop_id=loop.id, user_id=u2),
                FLLeg(loop_id=loop.id, giver_id=me, receiver_id=u2, offer_id=offer.id, need_id=need.id)])


def _second_opinion_inbox(db, client, w) -> None:
    from agora.modules.secondopinion.models import Candidate, Escalation

    esc = Escalation(requester_id=w["u2"].id, question="Is this gel artefact?", teaser="A gel question",
                     confidential=True, state="team")
    db.add(esc)
    db.flush()
    db.add(Candidate(escalation_id=esc.id, user_id=w["me"].id, step="team"))


def _outsideear_offer(db, client, w) -> None:
    from agora.modules.outsideear import crypto
    from agora.modules.outsideear.models import EarRequest, Offer

    req = EarRequest(requester_id=w["u2"].id, topics="authorship", situation_enc=crypto.enc("My PI took first author"),
                     named_parties_enc=crypto.enc(""), status="matching")
    db.add(req)
    db.flush()
    db.add(Offer(request_id=req.id, adviser_id=w["me"].id))


def _lab_inquiry(db, w, candidate: str, member: str) -> None:
    from datetime import timedelta

    from agora.core.db import utcnow
    from agora.modules.labrefs.models import Inquiry, Invite, Lab

    lab = Lab(name="Smith Lab", institution_domain="uni.example", pi_orcid="0000-0002-1825-0097", created_by=member)
    db.add(lab)
    db.flush()
    inq = Inquiry(lab_id=lab.id, candidate_id=candidate, expires_at=utcnow() + timedelta(days=7))
    db.add(inq)
    db.flush()
    db.add(Invite(inquiry_id=inq.id, member_id=member))


def _folklore(db, client, w) -> None:
    from agora.modules.folklore.models import Statement

    db.add(Statement(scope_kind="institution", scope_name="uni example", text="The core facility closes in August.",
                     submitter_id=w["u2"].id, status="visible", confirm_count=3))


def _race_alert(db, client, w) -> None:
    from agora.modules.raceradar.models import RadarAlert, RadarFingerprint

    fp = RadarFingerprint(group_id=w["g"].id, created_by=w["me"].id, label="draft A")
    db.add(fp)
    db.flush()
    db.add(RadarAlert(group_id=w["g"].id, fingerprint_id=fp.id, paper_key="arxiv:2301.01234",
                      paper={"title": "A similar preprint", "arxiv_id": "2301.01234"}))


def _handover_interview(db, client, w) -> None:
    from agora.modules.handover.models import HandoverInterview

    db.add(HandoverInterview(group_id=w["g"].id, leaver_id=w["me"].id))


def _data_request(db, client, w) -> None:
    from agora.modules.datafinder.models import DataCard, DataRequest

    card = DataCard(group_id=w["g3"].id, created_by=w["u2"].id, modality="RNA-seq", organism="mouse",
                    size_bucket="medium", access_terms="on_request")
    db.add(card)
    db.flush()
    db.add(DataRequest(hit_id="hit_contract", searcher_id=w["me"].id, card_id=card.id, group_id=w["g3"].id,
                       message="Could we reuse this?"))


def _review_invitation(db, client, w) -> None:
    from agora.modules.publishing.models import PubInvitation, PubManuscript

    ms = PubManuscript(group_id=w["g3"].id, created_by=w["u2"].id, title="Gut microbes and sleep")
    db.add(ms)
    db.flush()
    db.add(PubInvitation(manuscript_id=ms.id, reviewer_id=w["me"].id, invited_by=w["u2"].id))


def _grant_loan(db, client, w) -> None:
    from agora.modules.grantshelf.models import GrantApplication, GrantLoan

    app = GrantApplication(lender_id=w["me"].id, funder="NIH", scheme="R01", year=2024, field="neuro", outcome="funded")
    db.add(app)
    db.flush()
    db.add(GrantLoan(application_id=app.id, lender_id=w["me"].id, borrower_id=w["u2"].id, part="aims_page"))


# Seeds for list-only sections named in finding 20 (rows inserted directly; the item-action replay has the rest).
LIST_SEEDS = {
    "seals / My seals": lambda db, c, w: __import__("agora.modules.seal.service", fromlist=["x"]).seal_hash(
        db, w["me"].id, "a" * 64, "preprint"),
    "second-opinion / Expert inbox": _second_opinion_inbox,
    "favor-loops / My loops": _favor_loop,
    "grant-shelf / Loan requests to me": _grant_loan,
    "outside-ear / Offers": _outsideear_offer,
    "references / My inquiries": lambda db, c, w: _lab_inquiry(db, w, w["me"].id, w["u2"].id),
    "references / Inbox": lambda db, c, w: _lab_inquiry(db, w, w["u2"].id, w["me"].id),
    "folklore / Entries": _folklore,
    "race-radar / Alerts": _race_alert,
    "unfinished-business / Exit interviews": _handover_interview,
    "who-has-this-data / My requests": _data_request,
    "publishing / Review invitations": _review_invitation,
}

# Sections whose create form needs state this replay does not build (not checked here; keys reviewed by hand).
UNCHECKED = {
    "front-desk / My desks": "creating a desk resolves the paper over the network",
    "outside-ear / My requests": "needs an enabled pen name",
    "folklore / My statements": "needs verified insider status",
    "field-verdict / My questions": "needs verified practitioner status",
}


def test_fixture_present():
    assert LISTS, f"missing {FIXTURE}; run `npx vitest run -u src/lib/__tests__/contract.test.ts` in web/"


@pytest.mark.parametrize("spec", LISTS, ids=[s["section"] for s in LISTS])
def test_list_title(spec, db, client, make_user, monkeypatch):
    for f in FLAGS:
        monkeypatch.setenv(f"AGORA_FLAG_{f}", "1")
    from agora.core.config import get_settings

    get_settings.cache_clear()
    if spec["section"] in UNCHECKED:
        pytest.skip(UNCHECKED[spec["section"]])
    _, ids, world = make_world(db, make_user, spec)
    try:
        items = seeded_items(db, client, world, ids, spec, LIST_SEEDS.get(spec["section"]) or SEEDS.get(spec["section"]))
        if items is None:
            pytest.skip("no seed and no create form: not checked")
        if not items:
            pytest.skip("the seed did not produce a row for this member (state-specific list)")
        item = items[0]
        title, key = title_of(item, spec.get("titleKeys"))
        assert key and key != "id" and not key.endswith("_id"), \
            f"shows {title!r} (from {key or 'nothing'!r}); titleKeys {spec.get('titleKeys')} vs item keys {sorted(item)}"
        missing = [k for k in spec.get("metaKeys") or [] if k not in item]
        assert not missing, f"metaKeys not in the item: {missing}; item keys {sorted(item)}"
    finally:
        for undo in world["_restore"]:
            undo()
