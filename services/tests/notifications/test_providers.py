import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from agora.modules.notifications import providers as P


def _ec_pair():
    k = ec.generate_private_key(ec.SECP256R1())
    priv = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return priv.decode(), k.public_key()


def test_apns_jwt_es256_and_request():
    priv, pub = _ec_pair()
    seen = []

    def transport(req):
        seen.append(req)
        return P.HttpResponse(200)

    ap = P.APNsProvider(priv, "KEY123", "TEAM456", "org.agora.app", transport)
    res = ap.send("abcd", P.PushMessage("Hi", data={"kind": "k"}))
    assert res.status == P.OK
    req = seen[0]
    assert req.url == "https://api.push.apple.com/3/device/abcd"
    token = req.headers["authorization"].split(" ")[1]
    assert jwt.get_unverified_header(token)["kid"] == "KEY123"
    claims = jwt.decode(token, pub, algorithms=["ES256"])
    assert claims["iss"] == "TEAM456"
    payload = json.loads(req.body)
    assert payload["aps"]["alert"] == {"title": "Hi"}  # no body by default


def test_apns_token_cached_and_refreshed():
    priv, _ = _ec_pair()
    now = [1000.0]
    ap = P.APNsProvider(priv, "K", "T", "t", lambda r: P.HttpResponse(200), clock=lambda: now[0])
    t1 = ap.provider_token()
    now[0] += 600
    assert ap.provider_token() == t1
    now[0] += 3000
    assert ap.provider_token() != t1


@pytest.mark.parametrize("status,body,expected", [
    (410, {"reason": "Unregistered"}, P.UNREGISTERED),
    (400, {"reason": "BadDeviceToken"}, P.UNREGISTERED),
    (503, {}, P.TRANSIENT),
    (429, {"reason": "TooManyRequests"}, P.TRANSIENT),
    (400, {"reason": "PayloadEmpty"}, P.PERMANENT),
])
def test_apns_error_mapping(status, body, expected):
    priv, _ = _ec_pair()
    ap = P.APNsProvider(priv, "K", "T", "t", lambda r: P.HttpResponse(status, json.dumps(body).encode()))
    assert ap.send("x", P.PushMessage("t")).status == expected


def test_apns_transport_exception_is_transient():
    priv, _ = _ec_pair()

    def boom(req):
        raise OSError("down")

    assert P.APNsProvider(priv, "K", "T", "t", boom).send("x", P.PushMessage("t")).status == P.TRANSIENT


def _sa():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                          serialization.NoEncryption()).decode()
    return {"client_email": "svc@proj.iam.gserviceaccount.com", "private_key": pem, "project_id": "proj"}, k.public_key()


def test_fcm_oauth_then_send_and_cache():
    sa, pub = _sa()
    calls = []

    def transport(req):
        calls.append(req)
        if "oauth2" in req.url:
            assertion = req.body.decode().split("assertion=")[1]
            claims = jwt.decode(assertion, pub, algorithms=["RS256"], audience="https://oauth2.googleapis.com/token")
            assert claims["iss"] == sa["client_email"]
            return P.HttpResponse(200, b'{"access_token": "tok", "expires_in": 3600}')
        assert req.headers["authorization"] == "Bearer tok"
        return P.HttpResponse(200, b"{}")

    f = P.FCMProvider(sa, transport, clock=time.time)
    assert f.send("devtok", P.PushMessage("T", data={"kind": "x"})).status == P.OK
    assert f.send("devtok", P.PushMessage("T")).status == P.OK
    assert sum("oauth2" in c.url for c in calls) == 1
    sent = json.loads(calls[1].body)["message"]
    assert sent["notification"] == {"title": "T"} and sent["token"] == "devtok"


def test_fcm_unregistered_and_transient():
    sa, _ = _sa()
    state = {"code": 404}

    def transport(req):
        if "oauth2" in req.url:
            return P.HttpResponse(200, b'{"access_token": "t"}')
        st = "UNREGISTERED" if state["code"] == 404 else "UNAVAILABLE"
        return P.HttpResponse(state["code"], json.dumps({"error": {"status": st}}).encode())

    f = P.FCMProvider(sa, transport)
    assert f.send("x", P.PushMessage("t")).status == P.UNREGISTERED
    state["code"] = 503
    assert f.send("x", P.PushMessage("t")).status == P.TRANSIENT
