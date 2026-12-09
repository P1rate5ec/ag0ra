"""Route tier audit (third-pass audit N5). Lists every API route with the auth dependencies it declares and flags:

- MONEY: a mutating route (POST/PUT/PATCH/DELETE) whose path names a paid, payment, escrow, deal, contract or payout
  action but that does not require `require_adult_human` (18+, the founder 2026-12-06).
- UNCHECKED: a route a human who has not passed the age check can reach. Since N5, core.auth refuses such a human on
  every authenticated route except `core.auth.UNCHECKED_ROUTES`, so this lists exactly that allow-list.

Run: cd services && PYTHONPATH=$PWD AGORA_ENV=test .venv/bin/python -m tests.account.route_tiers
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from fastapi.routing import APIRoute

MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
MONEY_PATH = re.compile(r"(^|/)(pay|payments?|payouts?|escrow|checkout|invoices?|purchase|refunds?|deals?|contracts?|"
                        r"stripe|btcpay|wallets?|tips?|price|buy)(/|$|s/)")
# Mutating routes whose path matches MONEY_PATH but that move no money and bind no one (reviewed by hand).
MONEY_EXEMPT = {
    # Funding status poll by any party (or the worker): reads the chain, moves nothing; the parties were 18+-checked
    # when they created (Adult) or signed (AdultHuman) the deal.
    ("POST", "/v1/escrow/deals/{deal_id}/check-funding"),
}
AUTH_DEPS = {"get_principal", "get_principal_allow_banned", "require_human", "require_member_human",
             "require_adult_human", "require_adult", "require_member", "require_moderator", "require_admin",
             "get_agent_principal"}
ADULT_DEPS = {"require_adult_human", "require_adult"}


@dataclass
class RouteInfo:
    method: str
    path: str
    deps: frozenset[str]
    module: str


def _deps(dependant, acc: set[str]) -> set[str]:
    for d in dependant.dependencies:
        acc.add(getattr(d.call, "__name__", str(d.call)))
        _deps(d, acc)
    return acc


def routes() -> list[RouteInfo]:
    os.environ.setdefault("AGORA_ENV", "test")
    from agora.main import create_app

    out: list[RouteInfo] = []

    def walk(rs, prefix: str = "") -> None:
        for r in rs:
            if isinstance(r, APIRoute):
                deps = frozenset(_deps(r.dependant, set()))
                for m in sorted(r.methods or ()):
                    out.append(RouteInfo(m, prefix + r.path, deps, r.endpoint.__module__))
            elif hasattr(r, "original_router"):
                walk(r.original_router.routes, prefix + r.include_context.prefix)

    walk(create_app().routes)
    return out


def money_flags(rs: list[RouteInfo]) -> list[RouteInfo]:
    staff = {"require_admin", "require_moderator"}
    return [r for r in rs if r.method in MUTATING and MONEY_PATH.search(r.path.lower())
            and not (ADULT_DEPS & r.deps) and not (staff & r.deps) and "get_agent_principal" not in r.deps
            and (r.deps & AUTH_DEPS) and (r.method, r.path) not in MONEY_EXEMPT]


def unchecked_reachable(rs: list[RouteInfo]) -> list[RouteInfo]:
    from agora.core.auth import UNCHECKED_ROUTES

    return [r for r in rs if (r.method, r.path) in UNCHECKED_ROUTES]


def main() -> int:
    rs = routes()
    authed = [r for r in rs if r.deps & AUTH_DEPS]
    tiers: dict[str, int] = {}
    for r in authed:
        top = next((d for d in ("require_adult_human", "require_member_human", "require_admin", "require_moderator",
                                "get_agent_principal", "require_human", "get_principal_allow_banned", "get_principal")
                    if d in r.deps), "?")
        tiers[top] = tiers.get(top, 0) + 1
    print(f"{len(rs)} routes, {len(authed)} authenticated; strongest declared tier: {tiers}")
    print("Reachable before the age check (core.auth.UNCHECKED_ROUTES):")
    for r in unchecked_reachable(rs):
        print(f"  {r.method} {r.path}")
    flags = money_flags(rs)
    print(f"MONEY routes without require_adult_human: {len(flags)}")
    for r in flags:
        print(f"  {r.method} {r.path}  [{','.join(sorted(r.deps & AUTH_DEPS))}] {r.module}")
    return 1 if flags else 0


if __name__ == "__main__":
    raise SystemExit(main())
