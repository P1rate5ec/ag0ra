"""Web Push: subscription validation, VAPID header, RFC 8291 encryption (decrypted here as the browser would)."""
import base64
import json
import struct

import jwt
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import select

from agora.modules.notifications import providers, service, webpush
from agora.modules.notifications.models import PushDevice
from tests.conftest import auth

ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc123"


def browser_keys():
    priv = ec.generate_private_key(ec.SECP256R1())
    pub = priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return priv, pub, b"0123456789abcdef"


def sub_json(pub: bytes, auth_secret: bytes, endpoint: str = ENDPOINT) -> dict:
    return {"endpoint": endpoint, "keys": {"p256dh": webpush.b64u(pub), "auth": webpush.b64u(auth_secret)}}


def decrypt(body: bytes, ua_priv, ua_pub: bytes, auth_secret: bytes) -> bytes:
    salt, (rs, idlen) = body[:16], struct.unpack("!IB", body[16:21])
    as_pub = body[21:21 + idlen]
    ecdh = ua_priv.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
    ikm = HKDF(hashes.SHA256(), 32, auth_secret, b"WebPush: info\x00" + ua_pub + as_pub).derive(ecdh)
    cek = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(ikm)
    plain = AESGCM(cek).decrypt(nonce, body[21 + idlen:], None)
    assert rs == 4096 and plain.endswith(b"\x02")
    return plain[:-1]


def test_encrypt_roundtrip():
    priv, pub, secret = browser_keys()
    body = webpush.encrypt(b'{"title":"x"}', pub, secret)
    assert decrypt(body, priv, pub, secret) == b'{"title":"x"}'


def test_rejects_unknown_endpoints():
    _, pub, secret = browser_keys()
    for bad in ("http://fcm.googleapis.com/x", "https://169.254.169.254/latest", "https://evil.example/push",
                "https://fcm.googleapis.com:8443/x", "https://user:pw@fcm.googleapis.com/x"):
        with pytest.raises(webpush.SubscriptionError):
            webpush.normalize_subscription(sub_json(pub, secret, bad))
    with pytest.raises(webpush.SubscriptionError):
        webpush.normalize_subscription({"endpoint": ENDPOINT, "keys": {"p256dh": "AAAA", "auth": "BBBB"}})
    assert webpush.normalize_subscription(sub_json(pub, secret, "https://wns2-bl2p.notify.windows.com/w/?t=1"))


def test_provider_sends_vapid_and_maps_status():
    vapid = ec.generate_private_key(ec.SECP256R1())
    ua_priv, pub, secret = browser_keys()
    sent = []
    status = {"code": 201}

    def transport(req):
        sent.append(req)
        return providers.HttpResponse(status["code"])

    p = webpush.WebPushProvider(vapid, "mailto:ops@agora.example", transport, clock=lambda: 1_000_000)
    token = webpush.normalize_subscription(sub_json(pub, secret))
    msg = providers.PushMessage(title="New request", data={"kind": "request.received", "item_id": "i1"})
    assert p.send(token, msg).status == providers.OK
    req = sent[0]
    assert req.url == ENDPOINT and req.headers["content-encoding"] == "aes128gcm"
    t = req.headers["authorization"].split("t=")[1].split(",")[0]
    k = req.headers["authorization"].split("k=")[1]
    claims = jwt.decode(t, vapid.public_key(), algorithms=["ES256"], audience="https://fcm.googleapis.com",
                        options={"verify_exp": False})
    assert claims["sub"] == "mailto:ops@agora.example" and k == webpush.public_key_b64(vapid)
    payload = json.loads(decrypt(req.body, ua_priv, pub, secret))
    assert payload == {"title": "New request", "body": webpush.GENERIC_BODY, "kind": "request.received", "item_id": "i1"}
    status["code"] = 410
    assert p.send(token, msg).status == providers.UNREGISTERED
    status["code"] = 503
    assert p.send(token, msg).status == providers.TRANSIENT
    assert webpush.WebPushProvider().send(token, msg).status == providers.PERMANENT  # not configured


def test_load_private_key_raw_and_pem(monkeypatch):
    k = ec.generate_private_key(ec.SECP256R1())
    raw = webpush.b64u(k.private_numbers().private_value.to_bytes(32, "big"))
    pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                          serialization.NoEncryption()).decode()
    assert webpush.public_key_b64(webpush.load_private_key(raw)) == webpush.public_key_b64(k)
    assert webpush.public_key_b64(webpush.load_private_key(pem)) == webpush.public_key_b64(k)
    monkeypatch.setenv("AGORA_WEBPUSH_VAPID_PRIVATE_KEY", raw)
    assert webpush.configured_public_key() == webpush.public_key_b64(k)


def test_subscribe_routes(client, db, make_user, monkeypatch):
    u = make_user()
    assert client.get("/v1/notifications/webpush/public-key").json() == {"public_key": None, "configured": False}
    monkeypatch.setenv("AGORA_WEBPUSH_VAPID_PUBLIC_KEY", "BPUB")
    assert client.get("/v1/notifications/webpush/public-key").json()["configured"] is True
    _, pub, secret = browser_keys()
    body = sub_json(pub, secret)
    assert client.post("/v1/notifications/webpush/subscriptions", json=body, headers=auth(u)).status_code == 201
    _, pub2, secret2 = browser_keys()  # same endpoint, new keys: replaces, never duplicates
    assert client.post("/v1/notifications/webpush/subscriptions", json=sub_json(pub2, secret2), headers=auth(u)).status_code == 201
    devs = db.execute(select(PushDevice)).scalars().all()
    assert len(devs) == 1 and devs[0].platform == "web" and webpush.b64u(pub2) in devs[0].token
    bad = sub_json(pub, secret, "https://evil.example/x")
    assert client.post("/v1/notifications/webpush/subscriptions", json=bad, headers=auth(u)).status_code == 400
    # the generic device route validates web tokens too
    r = client.post("/v1/notifications/devices", json={"platform": "web", "token": json.dumps(bad)}, headers=auth(u))
    assert r.status_code == 400
    assert client.get("/v1/notifications/controls", headers=auth(u)).json()["webpush"]["subscriptions"] == 1
    r = client.delete(f"/v1/notifications/webpush/subscriptions?endpoint={ENDPOINT}", headers=auth(u))
    assert r.json() == {"removed": True}
    db.expire_all()
    assert service.devices_of(db, u.id) == []


def test_b64_helpers():
    assert webpush.b64u_dec(webpush.b64u(b"\x00\xff")) == b"\x00\xff"
    assert base64.urlsafe_b64decode(webpush.b64u(b"ab") + "==") == b"ab"
