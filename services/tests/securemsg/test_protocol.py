import copy

import pytest

from agora.modules.securemsg import protocol as p


def _pair():
    a, b = p.Device("ua"), p.Device("ub")
    a.device_id, b.device_id = "da", "db"
    return a, b


def test_xwing_roundtrip_and_lengths():
    seed = b"\x01" * 32
    pk = p.xwing_public_key(seed)
    assert len(pk) == p.XWING_PK == 1216
    ss, ct = p.xwing_encapsulate(pk)
    assert len(ct) == p.XWING_CT == 1120 and len(ss) == 32
    assert p.xwing_decapsulate(seed, ct) == ss
    assert p.xwing_decapsulate(b"\x02" * 32, ct) != ss  # ML-KEM implicit rejection: different secret, no error


def test_bundle_verifies_and_tamper_fails():
    a, _ = _pair()
    bundle = a.bundle()
    assert p.verify_bundle(bundle)
    bad = copy.deepcopy(bundle)
    pk = bytearray(p.b64d(bad["prekey"]["pk"]))
    pk[0] ^= 1
    bad["prekey"]["pk"] = p.b64e(bytes(pk))
    assert not p.verify_bundle(bad)
    only_ed = copy.deepcopy(bundle)
    only_ed["prekey"]["sig"]["mldsa65"] = p.b64e(b"\x00" * 3309)
    assert not p.verify_bundle(only_ed)  # both signatures are required


def test_message_roundtrip_multi_device():
    a, b = _pair()
    b2 = p.Device("ub")
    b2.device_id = "db2"
    out = p.encrypt_message(a, "conv-12345678", "unpublished result: p=0.003",
                            {"db": b.bundle(), "db2": b2.bundle()}, sent=1765000000)
    assert "unpublished" not in str(out)
    senders = {"da": a.bundle()}
    for dev in (b, b2):
        w = next(d for d in out["deliveries"] if d["device_id"] == dev.device_id)
        item = {"header": out["header"], "nonce": out["nonce"], "ciphertext": out["ciphertext"],
                "wrapped_key": w["wrapped_key"]}
        inner = p.decrypt_message(dev, item, senders)
        assert inner["body"] == "unpublished result: p=0.003" and inner["from_user"] == "ua"


def _item(out, i=0):
    return {"header": out["header"], "nonce": out["nonce"], "ciphertext": out["ciphertext"],
            "wrapped_key": out["deliveries"][i]["wrapped_key"]}


@pytest.mark.parametrize("mutate", ["header", "ciphertext", "kem_ct", "sender_key", "wrong_device", "erased_prekey"])
def test_every_failure_rejects(mutate):
    a, b = _pair()
    out = p.encrypt_message(a, "conv-12345678", "hi", {"db": b.bundle()}, sent=1)
    item, senders = _item(out), {"da": a.bundle()}
    if mutate == "header":
        item["header"] = {**item["header"], "conv": "conv-other000"}
    elif mutate == "ciphertext":
        ct = bytearray(p.b64d(item["ciphertext"]))
        ct[5] ^= 1
        item["ciphertext"] = p.b64e(bytes(ct))
    elif mutate == "kem_ct":
        k = bytearray(p.b64d(item["wrapped_key"]["kem_ct"]))
        k[-1] ^= 1
        item["wrapped_key"] = {**item["wrapped_key"], "kem_ct": p.b64e(bytes(k))}
    elif mutate == "sender_key":  # server swaps in a key it controls
        senders = {"da": p.Device("ua").bundle()}
    elif mutate == "wrong_device":
        b.device_id = "someone-else"
    elif mutate == "erased_prekey":
        for _ in range(3):
            b.rotate_prekey()
    with pytest.raises(p.E2EError):
        p.decrypt_message(b, item, senders)


def test_padding_hides_length():
    a, b = _pair()
    short = p.encrypt_message(a, "conv-12345678", "y", {"db": b.bundle()}, sent=1)
    longer = p.encrypt_message(a, "conv-12345678", "y" * 100, {"db": b.bundle()}, sent=1)
    assert len(short["ciphertext"]) == len(longer["ciphertext"])
    assert p.unpad(p.pad(b"abc")) == b"abc"
    with pytest.raises(p.E2EError):
        p.unpad(p.pad(b"abc")[:-1] + b"\x01")


def test_safety_number_symmetric_and_changes_with_keys():
    a, b = _pair()
    n1 = p.safety_number("ua", [a.bundle()], "ub", [b.bundle()])
    assert n1 == p.safety_number("ub", [b.bundle()], "ua", [a.bundle()])
    assert len(n1.replace(" ", "")) == 60
    a.rotate_prekey()  # prekey rotation does not change it
    assert n1 == p.safety_number("ua", [a.bundle()], "ub", [b.bundle()])
    assert n1 != p.safety_number("ua", [a.bundle(), p.Device("ua").bundle()], "ub", [b.bundle()])


def test_opens_message_written_by_web_client():
    """ts_vector.json is written by web/src/lib/securemsg/__tests__/protocol.test.ts (GEN_FIXTURE=1). Test keys only."""
    import json
    from pathlib import Path

    vec = json.loads((Path(__file__).parent / "ts_vector.json").read_text())
    me = p.Device.from_state(vec["recipient_state"])
    assert me.bundle()["prekey"]["pk"] == vec["recipient_bundle"]["prekey"]["pk"]
    assert me.bundle()["ik_mldsa65"] == vec["recipient_bundle"]["ik_mldsa65"]
    out = vec["message"]
    item = {"header": out["header"], "nonce": out["nonce"], "ciphertext": out["ciphertext"],
            "wrapped_key": out["deliveries"][0]["wrapped_key"]}
    inner = p.decrypt_message(me, item, {vec["sender_device"]: vec["sender_bundle"]})
    assert inner["body"] == "héllo from the browser ✓ 🔐"
    assert p.safety_number("user-pyth", [me.bundle()], "user-webby", [vec["sender_bundle"]]) == vec["safety_number"]
