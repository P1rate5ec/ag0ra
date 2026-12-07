"""Pure-Python Bitcoin helpers for the non-custodial 2-of-3 escrow.

Only public data lives here: compressed secp256k1 public key validation, the BIP-67 sorted 2-of-3
witness script, its P2WSH (bech32, BIP-173) address and a `wsh(sortedmulti(2,...))` output descriptor
with its BIP-380 checksum. No private keys, no signing, no network.
"""
from __future__ import annotations

import hashlib

# secp256k1 curve: y^2 = x^3 + 7 over F_p
P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F

HRP = {"mainnet": "bc", "testnet": "tb", "regtest": "bcrt"}

OP_2 = 0x52
OP_3 = 0x53
OP_CHECKMULTISIG = 0xAE


class InvalidKey(ValueError):
    pass


def validate_pubkey(hex_key: str) -> bytes:
    """Return the 33 bytes of a valid compressed secp256k1 public key, or raise InvalidKey."""
    try:
        raw = bytes.fromhex(hex_key.strip())
    except (ValueError, AttributeError) as exc:
        raise InvalidKey("public key must be hex") from exc
    if len(raw) != 33 or raw[0] not in (2, 3):
        raise InvalidKey("public key must be a 33-byte compressed key (02/03 prefix)")
    x = int.from_bytes(raw[1:], "big")
    if x >= P:
        raise InvalidKey("x coordinate out of range")
    y2 = (pow(x, 3, P) + 7) % P
    y = pow(y2, (P + 1) // 4, P)
    if (y * y) % P != y2:
        raise InvalidKey("point is not on secp256k1")
    return raw


def sorted_multisig_script(pubkeys: list[str], m: int = 2) -> bytes:
    """BIP-67: keys sorted lexicographically by their compressed serialisation, then OP_m <keys> OP_n CHECKMULTISIG."""
    keys = [validate_pubkey(k) for k in pubkeys]
    if len(keys) != 3 or len(set(keys)) != 3:
        raise InvalidKey("need exactly three distinct public keys")
    if m != 2:
        raise InvalidKey("escrow policy is 2-of-3")
    script = bytes([OP_2])
    for k in sorted(keys):
        script += bytes([33]) + k
    return script + bytes([OP_3, OP_CHECKMULTISIG])


# --- bech32 (BIP-173) ---------------------------------------------------------------------------
_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(values: list[int]) -> int:
    gen = [0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3]
    chk = 1
    for v in values:
        top = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if ((top >> i) & 1) else 0
    return chk


def _hrp_expand(hrp: str) -> list[int]:
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _convertbits(data: bytes, frombits: int, tobits: int) -> list[int]:
    acc = bits = 0
    out: list[int] = []
    maxv = (1 << tobits) - 1
    for b in data:
        acc = (acc << frombits) | b
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            out.append((acc >> bits) & maxv)
    if bits:
        out.append((acc << (tobits - bits)) & maxv)
    return out


def bech32_encode(hrp: str, data: list[int]) -> str:
    values = _hrp_expand(hrp) + data
    pm = _polymod(values + [0] * 6) ^ 1
    checksum = [(pm >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(_CHARSET[d] for d in data + checksum)


def segwit_v0_address(program: bytes, network: str = "mainnet") -> str:
    if network not in HRP:
        raise ValueError(f"unknown network {network!r}")
    return bech32_encode(HRP[network], [0] + _convertbits(program, 8, 5))


def p2wsh_address(witness_script: bytes, network: str = "mainnet") -> str:
    return segwit_v0_address(hashlib.sha256(witness_script).digest(), network)


# --- output descriptors (BIP-380 checksum) ------------------------------------------------------
_INPUT_CHARSET = (
    "0123456789()[],'/*abcdefgh@:$%{}IJKLMNOPQRSTUVWXYZ&+-.;<=>?!^_|~ijklmnopqrstuvwxyzABCDEFGH`#\"\\ "
)
_CHECKSUM_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _desc_polymod(c: int, val: int) -> int:
    c0 = c >> 35
    c = ((c & 0x7FFFFFFFF) << 5) ^ val
    if c0 & 1:
        c ^= 0xF5DEE51989
    if c0 & 2:
        c ^= 0xA9FDCA3312
    if c0 & 4:
        c ^= 0x1BAB10E32D
    if c0 & 8:
        c ^= 0x3706B1677A
    if c0 & 16:
        c ^= 0x644D626FFD
    return c


def descriptor_checksum(desc: str) -> str:
    c, cls, clscount = 1, 0, 0
    for ch in desc:
        pos = _INPUT_CHARSET.find(ch)
        if pos == -1:
            raise ValueError("invalid descriptor character")
        c = _desc_polymod(c, pos & 31)
        cls = cls * 3 + (pos >> 5)
        clscount += 1
        if clscount == 3:
            c = _desc_polymod(c, cls)
            cls, clscount = 0, 0
    if clscount:
        c = _desc_polymod(c, cls)
    for _ in range(8):
        c = _desc_polymod(c, 0)
    c ^= 1
    return "".join(_CHECKSUM_CHARSET[(c >> (5 * (7 - i))) & 31] for i in range(8))


def sortedmulti_descriptor(pubkeys: list[str]) -> str:
    """`wsh(sortedmulti(2,k1,k2,k3))#checksum`; keys are listed as given (sortedmulti sorts them itself)."""
    keys = [validate_pubkey(k).hex() for k in pubkeys]
    sorted_multisig_script(keys)  # validates count and distinctness
    body = f"wsh(sortedmulti(2,{','.join(keys)}))"
    return f"{body}#{descriptor_checksum(body)}"


def escrow_output(pubkeys: list[str], network: str = "mainnet") -> dict[str, str]:
    script = sorted_multisig_script(pubkeys)
    return {
        "witness_script": script.hex(),
        "address": p2wsh_address(script, network),
        "descriptor": sortedmulti_descriptor(pubkeys),
        "network": network,
    }
