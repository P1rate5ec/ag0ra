import pytest

from agora.modules.escrow import money
from agora.modules.escrow.providers import ROLES, FakePsbtCoordinator, can_spend, required_cosigners


def test_fee_exact():
    assert money.fee_minor(10_000, 300) == 300
    assert money.fee_minor(1, 300) == 0
    assert money.fee_minor(17, 300) == 1  # 0.51 rounds half up to 1
    assert money.fee_minor(50, 100) == 1  # 0.5 -> 1
    assert money.fee_minor(49, 100) == 0
    assert money.fee_minor(999, 10_000) == 999
    assert money.fee_minor(999, 0) == 0
    with pytest.raises(ValueError):
        money.fee_minor(100, 10_001)
    with pytest.raises(ValueError):
        money.fee_minor(-1, 100)


@pytest.mark.parametrize("amount", [0, 1, 7, 99, 12_345, 10**12 + 3])
@pytest.mark.parametrize("bps", [0, 1, 250, 300, 9_999, 10_000])
def test_release_sums_exactly(amount, bps):
    br = money.release_breakdown(amount, bps)
    assert br["fee"] + br["seller_net"] == amount and br["seller_net"] >= 0


@pytest.mark.parametrize("amount", [1, 3, 101, 99_999])
@pytest.mark.parametrize("b", [0, 3_333, 5_000, 7_500, 10_000])
def test_split_sums_exactly(amount, b):
    s = money.split(amount, b, 10_000 - b, 300)
    assert s["buyer_refund"] + s["seller_net"] + s["fee"] == amount
    assert s["buyer_refund"] == amount * b // 10_000


def test_split_rejects_bad_bps():
    with pytest.raises(ValueError):
        money.split(100, 5_000, 4_000, 0)


def test_policy_agora_alone_can_never_spend():
    assert not can_spend({"agora"})
    assert not can_spend({"buyer"}) and not can_spend({"seller"}) and not can_spend(set())
    assert not can_spend({"agora", "intruder"})
    for a in ROLES:
        for b in ROLES:
            assert can_spend({a, b}) == (a != b)
    for outcome in ("release", "dispute_seller_wins", "dispute_buyer_wins", "mutual_refund"):
        signers = required_cosigners(outcome)
        assert signers != {"agora"} and len(signers) == 2 and can_spend(signers)
    assert "agora" not in required_cosigners("release")


def test_fake_coordinator_refuses_single_signature():
    c = FakePsbtCoordinator()
    pid = c.build("wsh(...)", {"x": 1})
    c.add_signature(pid, "agora")
    with pytest.raises(PermissionError):
        c.finalize(pid)
    c.add_signature(pid, "agora")  # signing twice does not count twice
    with pytest.raises(PermissionError):
        c.finalize(pid)
    c.add_signature(pid, "seller")
    assert c.finalize(pid).startswith("txid_")
