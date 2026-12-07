"""Exact integer maths for ownership shares and revenue statements. No floats."""
from __future__ import annotations

TOTAL_BPS = 10_000


def largest_remainder(weights: dict[str, int], total: int) -> dict[str, int]:
    """Split integer `total` proportionally to integer `weights`; parts sum to exactly `total`.
    Ties break by key order, so the result is deterministic."""
    keys = sorted(weights)
    wsum = sum(weights[k] for k in keys)
    if not keys or wsum <= 0:
        raise ValueError("need positive weights")
    base = {k: total * weights[k] // wsum for k in keys}
    left = total - sum(base.values())
    order = sorted(keys, key=lambda k: (-((total * weights[k]) % wsum), k))
    for k in order[:left]:
        base[k] += 1
    return base


def ownership_shares(basis: str, units: dict[str, int]) -> dict[str, int]:
    """Basis points summing to 10000. `equal`: each group the same; `contribution`: by units."""
    if not units:
        raise ValueError("no contributing members")
    weights = {g: 1 for g in units} if basis == "equal" else {g: max(0, int(u)) for g, u in units.items()}
    if sum(weights.values()) <= 0:
        weights = {g: 1 for g in units}
    return largest_remainder(weights, TOTAL_BPS)


def redistribute(shares: dict[str, int], leaver: str) -> dict[str, int]:
    """Give a leaver's share to the remaining holders pro rata, keeping the sum at 10000."""
    rest = {g: b for g, b in shares.items() if g != leaver}
    if not rest or sum(rest.values()) == 0:
        raise ValueError("nobody left to hold the shares")
    return largest_remainder(rest, TOTAL_BPS)


def revenue_lines(amount_minor: int, reserve_bps: int, shares: dict[str, int]) -> tuple[int, list[dict]]:
    """(reserve_minor, per-group lines). reserve + sum(lines) == amount_minor exactly."""
    if amount_minor < 0 or not 0 <= reserve_bps <= TOTAL_BPS:
        raise ValueError("bad amount or reserve")
    reserve = amount_minor * reserve_bps // TOTAL_BPS
    parts = largest_remainder({g: b for g, b in shares.items() if b > 0}, amount_minor - reserve)
    return reserve, [{"group_id": g, "share_bps": shares[g], "amount_minor": parts[g]} for g in sorted(parts)]
