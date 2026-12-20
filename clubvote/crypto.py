"""Cryptography for Club Vote.

* Ed25519 member keys: a member proves "I am on the roster" when asking for a voting credential.
* RSA blind signatures (Chaum, RSA-FDH): the club signs a credential without seeing it, so the
  credential that later appears in a ballot cannot be linked to the member who asked for it.

This is textbook RSA-FDH blind signing for a weekend prototype. A production system should use
RFC 9474 (RSABSSA) and an audited library.
"""

from __future__ import annotations

import base64
import hashlib
import math
import secrets

from cryptography.hazmat.primitives.asymmetric import ed25519, rsa

DOMAIN = b"CLUBVOTE1"


# ----------------------------------------------------------------- encoding helpers

def b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def int_to_bytes(x: int, length: int) -> bytes:
    return x.to_bytes(length, "big")


# ----------------------------------------------------------------- Ed25519 member keys

def new_member_key() -> tuple[str, str]:
    """Returns (private_hex, public_hex)."""
    sk = ed25519.Ed25519PrivateKey.generate()
    return sk.private_bytes_raw().hex(), sk.public_key().public_bytes_raw().hex()


def ed_sign(private_hex: str, message: bytes) -> bytes:
    return ed25519.Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private_hex)).sign(message)


def ed_verify(public_hex: str, message: bytes, signature: bytes) -> bool:
    try:
        ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_hex)).verify(signature, message)
        return True
    except Exception:
        return False


# ----------------------------------------------------------------- RSA blind signatures

class BlindKey:
    """Public part of the club's credential-signing key."""

    def __init__(self, n: int, e: int):
        self.n = n
        self.e = e
        self.size = (n.bit_length() + 7) // 8

    def to_json(self) -> dict:
        return {"n": hex(self.n), "e": self.e}

    @classmethod
    def from_json(cls, d: dict) -> "BlindKey":
        return cls(int(d["n"], 16), int(d["e"]))

    def fdh(self, election_id: str, token: bytes) -> int:
        """Full-domain hash of the credential, bound to one election."""
        seed = DOMAIN + b"|" + election_id.encode() + b"|" + token
        out = b""
        counter = 0
        while len(out) < self.size + 16:
            out += hashlib.sha512(seed + counter.to_bytes(4, "big")).digest()
            counter += 1
        return int.from_bytes(out[: self.size + 16], "big") % self.n

    def blind(self, election_id: str, token: bytes) -> tuple[int, int]:
        """Returns (blinded_message, r). Keep r secret until unblinding."""
        m = self.fdh(election_id, token)
        while True:
            r = secrets.randbelow(self.n - 2) + 2
            if math.gcd(r, self.n) == 1:
                break
        return (m * pow(r, self.e, self.n)) % self.n, r

    def unblind(self, blind_signature: int, r: int) -> int:
        return (blind_signature * pow(r, -1, self.n)) % self.n

    def verify(self, election_id: str, token: bytes, signature: int) -> bool:
        if not 0 < signature < self.n:
            return False
        return pow(signature, self.e, self.n) == self.fdh(election_id, token)


class BlindSigner(BlindKey):
    """The club's secret signing key. Never leaves the organizer's machine."""

    def __init__(self, n: int, e: int, d: int):
        super().__init__(n, e)
        self.d = d

    @classmethod
    def generate(cls, bits: int = 2048) -> "BlindSigner":
        k = rsa.generate_private_key(public_exponent=65537, key_size=bits)
        nums = k.private_numbers()
        return cls(nums.public_numbers.n, nums.public_numbers.e, nums.d)

    def secret_json(self) -> dict:
        return {"n": hex(self.n), "e": self.e, "d": hex(self.d)}

    @classmethod
    def from_secret_json(cls, d: dict) -> "BlindSigner":
        return cls(int(d["n"], 16), int(d["e"]), int(d["d"], 16))

    def public(self) -> BlindKey:
        return BlindKey(self.n, self.e)

    def sign_blinded(self, blinded: int) -> int:
        if not 0 < blinded < self.n:
            raise ValueError("blinded message out of range")
        return pow(blinded, self.d, self.n)
