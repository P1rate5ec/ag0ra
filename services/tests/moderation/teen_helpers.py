"""Test helpers for the rule for younger members (moderation/teen.py, third-pass N2, review safety #4).

`chosen_group`: a group that counts through the tenure path. A third person hosts it; the adult came in through an
ordinary member's invite (not through a gatekeeper), is not connected to any gatekeeper, and joined two weeks before
the younger member; the younger member joined by their own join request and has been there longer than the minimum.

`bait_group`: the review's manufactured-reach scenario (must NOT count): A creates the group and lets B in, B waits,
the younger member asks to join and A approves."""
from datetime import timedelta

from agora.core import groups as core
from agora.modules.groups import api as gapi


def chosen_group(db, make_user, adult, kid, hours: int = 73, kind: str = "study", adult_days_before: int = 15):
    host, member = make_user("Host"), make_user("Member")
    g = core.create_group(db, "Lab", host.id, [member.id], kind=kind)
    gapi.record_origin(db, g.id, host.id, "created", host.id, True)
    gapi.record_origin(db, g.id, member.id, "direct", host.id, False)
    core.add_member(db, g.id, adult.id)
    gapi.record_origin(db, g.id, adult.id, "invite", member.id, True)
    m = core.add_member(db, g.id, kid.id)
    gapi.record_origin(db, g.id, kid.id, "join_request", host.id, True)
    m.joined_at = m.joined_at - timedelta(hours=hours)
    core.membership(db, g.id, adult.id).joined_at = m.joined_at - timedelta(days=adult_days_before)
    db.commit()
    return g


def bait_group(db, a, b, kid, hours: int = 100, b_days_before: int = 30, kind: str = "study"):
    g = core.create_group(db, "Totally normal club", a.id, [], kind=kind)
    gapi.record_origin(db, g.id, a.id, "created", a.id, True)
    core.add_member(db, g.id, b.id)
    gapi.record_origin(db, g.id, b.id, "join_request", a.id, True)
    m = core.add_member(db, g.id, kid.id)
    gapi.record_origin(db, g.id, kid.id, "join_request", a.id, True)
    m.joined_at = m.joined_at - timedelta(hours=hours)
    core.membership(db, g.id, b.id).joined_at = m.joined_at - timedelta(days=b_days_before)
    db.commit()
    return g
