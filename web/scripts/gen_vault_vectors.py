"""Generate deterministic agora-vault/v1 test vectors for the web crypto tests from the Python reference.

Run: cd services && .venv/bin/python ../web/scripts/gen_vault_vectors.py > ../web/src/lib/vault/__tests__/vectors.json
"""
import hashlib
import json
import os

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from agora.modules.vault import protocol as p

priv_raw = bytes(range(1, 33))
priv = X25519PrivateKey.from_private_bytes(priv_raw)
pub = p._raw_pub(priv.public_key())
plaintext = "A falsifiable idea: soil fungi route nitrogen to seedlings. ✓".encode()
body, k = p.encrypt_entry(plaintext, p.b64e(pub))
meta_nonce = os.urandom(12)
meta_ct = AESGCM(k).encrypt(meta_nonce, json.dumps({"title": "Fungi"}).encode(), b"agora-vault/v1|meta")
assert p.unwrap_key(body["owner_wrapped_key"], priv) == k
print(json.dumps({
    "private_key_raw_b64": p.b64e(priv_raw),
    "public_key_b64": p.b64e(pub),
    "plaintext_utf8": plaintext.decode(),
    "sha256": hashlib.sha256(plaintext).hexdigest(),
    "entry_key_b64": p.b64e(k),
    "ciphertext": body["ciphertext"],
    "nonce": body["nonce"],
    "owner_wrapped_key": body["owner_wrapped_key"],
    "encrypted_meta": {"nonce": p.b64e(meta_nonce), "ct": p.b64e(meta_ct)},
}, indent=2, ensure_ascii=False))
