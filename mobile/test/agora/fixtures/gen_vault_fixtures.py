"""Generates vault_v1.json from the Python reference (services/agora/modules/vault/protocol.py).

Run: cd services && .venv/bin/python -I ../mobile/test/agora/fixtures/gen_vault_fixtures.py
"""
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../../services"))
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey  # noqa: E402
from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: E402

from agora.modules.vault import protocol as p  # noqa: E402

owner = X25519PrivateKey.from_private_bytes(bytes(range(1, 33)))
owner_pub = p.b64e(p._raw_pub(owner.public_key()))
plaintext = "Idea: use MCMC on the lab's sparse dataset. Ünïcode ok.".encode()

# Random path, exactly as a Python client would do it.
body, k = p.encrypt_entry(plaintext, owner_pub)
assert p.decrypt_entry(body["ciphertext"], body["nonce"], p.unwrap_key(body["owner_wrapped_key"], owner)) == plaintext

# Deterministic wrap: fixed ephemeral key and nonce, same math as protocol.wrap_key.
eph = X25519PrivateKey.from_private_bytes(bytes(range(101, 133)))
epk = p._raw_pub(eph.public_key())
rpk = p.b64d(owner_pub)
kek = p._kek(eph.exchange(owner.public_key()), epk, rpk)
wrap_nonce = bytes(range(200, 212))
det_env = {"v": 1, "alg": p.ALG, "epk": p.b64e(epk), "nonce": p.b64e(wrap_nonce),
           "ct": p.b64e(AESGCM(kek).encrypt(wrap_nonce, k, epk + rpk))}
content_nonce = bytes(range(50, 62))
det_ct = AESGCM(k).encrypt(content_nonce, plaintext, p.CONTENT_AAD)

out = {
    "owner_private_key": p.b64e(bytes(range(1, 33))),
    "owner_public_key": owner_pub,
    "plaintext_utf8": plaintext.decode(),
    "sha256": hashlib.sha256(plaintext).hexdigest(),
    "entry_key": p.b64e(k),
    "random_body": body,
    "deterministic": {
        "ephemeral_private_key": p.b64e(bytes(range(101, 133))),
        "wrap_nonce": p.b64e(wrap_nonce),
        "envelope": det_env,
        "content_nonce": p.b64e(content_nonce),
        "ciphertext": p.b64e(det_ct),
    },
}
json.dump(out, open(os.path.join(os.path.dirname(__file__), "vault_v1.json"), "w"), indent=2)
print("ok")
