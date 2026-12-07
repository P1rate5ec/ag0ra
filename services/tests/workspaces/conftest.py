"""Workspace test fixtures: fake VPS provider, in-memory payments, governance switched off by default."""
from __future__ import annotations

import base64
import os

import pytest

from agora.core.groups import create_group
from agora.modules.workspaces import providers, service


class FakePayments:
    def __init__(self):
        self.balances: dict[str, int] = {}
        self.charges: dict[str, int] = {}

    def get_or_create_wallet(self, db, owner_kind, owner_id, currency="USD"):
        wid = f"w-{owner_kind}-{owner_id}"
        self.balances.setdefault(wid, 0)
        return {"wallet_id": wid, "balance_minor": self.balances[wid], "currency": currency}

    def wallet_balance(self, db, wallet_id):
        return self.balances.get(wallet_id, 0)

    def charge_wallet(self, db, wallet_id, amount_minor, memo, idempotency_key):
        if idempotency_key in self.charges:
            return True
        if self.balances.get(wallet_id, 0) < amount_minor:
            return False
        self.balances[wallet_id] -= amount_minor
        self.charges[idempotency_key] = amount_minor
        return True

    def fund(self, group_id, amount):
        wid = f"w-group-{group_id}"
        self.balances[wid] = self.balances.get(wid, 0) + amount


@pytest.fixture
def pay(monkeypatch):
    fp = FakePayments()
    from agora.modules.payments import api as payments

    for name in ("get_or_create_wallet", "wallet_balance", "charge_wallet"):
        monkeypatch.setattr(payments, name, getattr(fp, name))
    return fp


@pytest.fixture
def vps():
    fake = providers.FakeVpsProvider()
    providers.set_provider(fake)
    yield fake
    providers.set_provider(None)


@pytest.fixture(autouse=True)
def no_governance(monkeypatch):
    monkeypatch.setattr(service, "_governance", lambda: None)


def pubkey() -> str:
    return base64.b64encode(os.urandom(32)).decode()


@pytest.fixture
def team(db, make_user):
    admin, member, outsider = make_user("Ada"), make_user("Ben"), make_user("Out")
    group = create_group(db, "Lab Group", admin.id, [member.id], ai_policy="read")
    db.commit()
    return {"admin": admin, "member": member, "outsider": outsider, "group": group}


def create_body(admin_id: str, **kw) -> dict:
    body = {"region": "ams", "plan": "small-1c-2g", "template": "mix",
            "admin_keys": [{"user_id": admin_id, "public_key": pubkey()}], "upload_rules": ["strip_metadata"]}
    body.update(kw)
    return body
