"""Review finding 9: a retried event subscriber of an `off` module is held (not run, not dead-lettered) and runs
once the module is back on."""
from __future__ import annotations

from agora.core import events, release, sideeffects


def test_retry_of_an_off_modules_handler_is_held_until_it_is_on(launch, db):
    ran: list[dict] = []

    def handler(db, payload):
        ran.append(payload)

    handler.__module__ = "agora.modules.missingpiece.handlers"
    handler.__qualname__ = "review9_handler"
    events._handlers.setdefault("review9.evt", []).append(handler)
    try:
        launch.setenv("AGORA_FEATURE_MISSINGPIECE", "off")
        release.reload()
        rid = sideeffects.enqueue(db, events.RETRY_KIND, {"event_id": "e1", "event_type": "review9.evt",
                                                          "handler": events.handler_name(handler), "payload": {"x": 1}})
        out = sideeffects.drain(db)
        row = db.get(sideeffects.SideEffect, rid)
        assert ran == [] and out.get("held") == 1  # before: the off module's handler ran
        assert row.status == "pending" and row.attempts == 0 and row.last_error == "held: module off"
        launch.setenv("AGORA_FEATURE_MISSINGPIECE", "ga")
        release.reload()
        sideeffects.drain(db)
        assert ran == [{"type": "review9.evt", "x": 1}] and row.status == "done"
    finally:
        events._handlers["review9.evt"].remove(handler)
