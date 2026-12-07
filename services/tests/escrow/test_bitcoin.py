"""Known vectors: BIP-173 P2WSH, BIP-380 checksum; 2-of-3 vectors cross-checked against the embit library."""
import pytest

from agora.modules.escrow import bitcoin

G1 = "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"  # 1*G
G2 = "02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5"  # 2*G
G3 = "02f9308a019258c31049344f85f89d5229b531c845836f99b08601f113bce036f9"  # 3*G


def test_bip173_p2wsh_vectors():
    script = bytes.fromhex("21" + G1 + "ac")
    assert bitcoin.p2wsh_address(script) == "bc1qrp33g0q5c5txsp9arysrx4k6zdkfs4nce4xj0gdcccefvpysxf3qccfmv3"
    assert bitcoin.p2wsh_address(script, "testnet") == \
        "tb1qrp33g0q5c5txsp9arysrx4k6zdkfs4nce4xj0gdcccefvpysxf3q0sl5k7"


def test_bip380_checksum_vector():
    assert bitcoin.descriptor_checksum("raw(deadbeef)") == "89f8spxm"


def test_pubkey_validation():
    assert bitcoin.validate_pubkey(G1.upper()).hex() == G1
    for bad in ["", "zz", G1[:-2], "04" + G1[2:], "05" + G1[2:],
                "02" + "ff" * 32,  # x >= p
                "02" + "00" * 31 + "05"]:  # x=5: 5^3+7=132 is not a square mod p
        with pytest.raises(bitcoin.InvalidKey):
            bitcoin.validate_pubkey(bad)


def test_bip67_sorting_is_order_independent():
    a = bitcoin.sorted_multisig_script([G3, G1, G2])
    b = bitcoin.sorted_multisig_script([G2, G3, G1])
    assert a == b
    assert a.hex() == "5221" + G1 + "21" + G2 + "21" + G3 + "53ae"


def test_bip67_sorts_by_full_serialisation_not_x():
    k03 = "03" + G1[2:]  # same x as G1, odd y: sorts after every 02-prefixed key
    script = bitcoin.sorted_multisig_script([k03, G2, G3])
    assert script.hex().index(G2) < script.hex().index(G3) < script.hex().index(k03)


def test_needs_three_distinct_keys():
    with pytest.raises(bitcoin.InvalidKey):
        bitcoin.sorted_multisig_script([G1, G1, G2])
    with pytest.raises(bitcoin.InvalidKey):
        bitcoin.sorted_multisig_script([G1, G2])


@pytest.mark.parametrize("network,address", [
    ("mainnet", "bc1qztp0l0rwc8846ardl02fkyrrx43p96j47scz8l7qz3vnfteqc4eqtfqwcm"),
    ("testnet", "tb1qztp0l0rwc8846ardl02fkyrrx43p96j47scz8l7qz3vnfteqc4equpkpz5"),
    ("regtest", "bcrt1qztp0l0rwc8846ardl02fkyrrx43p96j47scz8l7qz3vnfteqc4eq3cu8hw"),
])
def test_2of3_p2wsh_address(network, address):
    out = bitcoin.escrow_output([G3, G1, G2], network)
    assert out["address"] == address


def test_sortedmulti_descriptor():
    desc = bitcoin.sortedmulti_descriptor([G3, G1, G2])
    assert desc == f"wsh(sortedmulti(2,{G3},{G1},{G2}))#daxwzwy2"


def test_unknown_network():
    with pytest.raises(ValueError):
        bitcoin.escrow_output([G1, G2, G3], "signet-ish")
