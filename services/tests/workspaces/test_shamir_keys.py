import itertools
import os

import pytest

from agora.core.errors import BadRequest
from agora.modules.workspaces import keys, shamir


def test_gf_inverse():
    for a in range(1, 256):
        assert shamir.gf_mul(a, shamir.gf_div(1, a)) == 1


@pytest.mark.parametrize("k,n", [(1, 1), (2, 3), (3, 5), (5, 5)])
def test_split_combine_every_k_subset(k, n):
    secret = os.urandom(33)
    shares = shamir.split(secret, k, n)
    for subset in itertools.combinations(shares, k):
        assert shamir.combine(list(subset)) == secret


def test_fewer_than_k_does_not_reveal():
    secret = b"\x00" * 16
    shares = shamir.split(secret, 3, 5)
    assert shamir.combine(shares[:2]) != secret  # overwhelmingly likely with random coefficients


def test_encode_decode_and_errors():
    s = shamir.split(b"hi", 2, 2)
    assert shamir.combine([shamir.decode_share(shamir.encode_share(x)) for x in s]) == b"hi"
    with pytest.raises(ValueError):
        shamir.split(b"x", 3, 2)
    with pytest.raises(ValueError):
        shamir.combine([s[0], s[0]])


def test_age_recipient_roundtrip_and_fingerprint():
    raw = os.urandom(32)
    r = keys.to_age_recipient(raw)
    assert r.startswith("age1") and len(r) == 62
    assert keys.from_age_recipient(r) == raw
    assert keys.parse_public_key(r) == raw
    assert len(keys.fingerprint(raw)) == 39


def test_age_recipient_known_vector():
    # bech32 of 32 zero bytes with hrp "age" (computed with the reference BIP-173 algorithm)
    assert keys.to_age_recipient(bytes(32)).startswith("age1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq")


def test_bad_keys_rejected():
    good = keys.to_age_recipient(os.urandom(32))
    broken = good[:-1] + ("p" if good[-1] == "q" else "q")  # always a different checksum character
    for bad in ["", "not base64!!", "AAAA", "age1qqqq", broken]:
        with pytest.raises(BadRequest):
            keys.parse_public_key(bad)


def test_vultr_never_default(db, monkeypatch):
    from agora.modules.workspaces import providers

    monkeypatch.delenv("AGORA_WORKSPACES_ENABLE_REAL_PROVIDER", raising=False)
    providers.set_provider(None)
    with pytest.raises(providers.ProviderError):
        providers.get_provider("vultr", db)
    assert isinstance(providers.get_provider("fake", db), providers.FakeVpsProvider)
