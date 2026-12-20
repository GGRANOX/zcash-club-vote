"""Club Vote wire format: the election manifest and the four memo messages.

Every message is the text memo of an Orchard-to-Orchard Zcash transaction (max 512 bytes):

  REQ     member  -> ballot box   CLUBVOTE1 REQ <election> <member#> <blinded> <member_sig>
  TOKEN   club    -> member       CLUBVOTE1 TOKEN <election> <member#> <blind_signature>
  BALLOT  anyone  -> ballot box   CLUBVOTE1 BALLOT <election> <option#> <credential> <signature>
  RESULT  club    -> ballot box   CLUBVOTE1 RESULT <election> <sha256 of results.json>
  PAYOUT  club    -> winner payee CLUBVOTE1 PAYOUT <election> <option#> <sha256 of results.json>

RESULT and PAYOUT travel in the same transaction: publishing the result and paying the budget
to the winning option are one atomic, auditable step.

Binary values are base64url without padding.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .crypto import b64d, b64e, BlindKey

PREFIX = "CLUBVOTE1"
MEMO_MAX = 512


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ----------------------------------------------------------------- manifest

@dataclass
class Manifest:
    """Everything a member or auditor needs to know about one vote. Published to the club."""

    data: dict

    @property
    def election_id(self) -> str:
        return sha256_hex(canonical(self.data))[:16]

    @property
    def title(self) -> str:
        return self.data["title"]

    @property
    def options(self) -> list[str]:
        return self.data["options"]

    @property
    def roster(self) -> list[dict]:
        return self.data["roster"]

    @property
    def ballot_box(self) -> str:
        return self.data["ballot_box"]

    @property
    def blind_key(self) -> BlindKey:
        return BlindKey.from_json(self.data["blind_key"])

    @property
    def budget(self) -> dict | None:
        """{"amount_zat": int, "payees": [address per option]} or None if the vote spends nothing."""
        return self.data.get("budget")

    @property
    def opens_at(self) -> int:
        return int(self.data["opens_at"])

    @property
    def registration_ends(self) -> int:
        return int(self.data["registration_ends"])

    @property
    def voting_ends(self) -> int:
        return int(self.data["voting_ends"])

    def to_json(self) -> dict:
        return {"election_id": self.election_id, **self.data}

    @classmethod
    def from_json(cls, d: dict) -> "Manifest":
        d = dict(d)
        claimed = d.pop("election_id", None)
        m = cls(d)
        if claimed is not None and claimed != m.election_id:
            raise ValueError("manifest was modified: election id does not match its contents")
        return m

    @classmethod
    def create(cls, *, title, question, options, roster, ballot_box, blind_key: BlindKey,
               opens_at, registration_ends, voting_ends, network="regtest", viewing_key=None,
               budget_zat: int = 0, payees: list[str] | None = None) -> "Manifest":
        if not 2 <= len(options) <= 9:
            raise ValueError("between 2 and 9 options")
        if not opens_at < registration_ends < voting_ends:
            raise ValueError("need opens_at < registration_ends < voting_ends")
        if budget_zat and (not payees or len(payees) != len(options)):
            raise ValueError("a budget needs one payee address per option")
        names = [m["name"] for m in roster]
        if len(set(names)) != len(names):
            raise ValueError("duplicate member name in roster")
        return cls({
            "version": 1,
            "network": network,
            "title": title,
            "question": question,
            "options": list(options),
            "roster": [{"name": m["name"], "pubkey": m["pubkey"], "address": m["address"]} for m in roster],
            "ballot_box": ballot_box,
            "ballot_box_viewing_key": viewing_key,
            "blind_key": blind_key.to_json(),
            "budget": {"amount_zat": int(budget_zat), "payees": list(payees)} if budget_zat else None,
            "opens_at": int(opens_at),
            "registration_ends": int(registration_ends),
            "voting_ends": int(voting_ends),
        })


# ----------------------------------------------------------------- memos

@dataclass(frozen=True)
class Req:
    election: str
    member: int
    blinded: int
    signature: bytes


@dataclass(frozen=True)
class Token:
    election: str
    member: int
    blind_signature: int


@dataclass(frozen=True)
class Ballot:
    election: str
    option: int
    credential: bytes
    signature: int


@dataclass(frozen=True)
class Result:
    election: str
    results_hash: str


@dataclass(frozen=True)
class Payout:
    election: str
    option: int
    results_hash: str


class MemoError(ValueError):
    pass


def req_signed_part(election: str, member: int, blinded: int) -> bytes:
    return f"{PREFIX} REQ {election} {member} {b64e(blinded.to_bytes(256, 'big'))}".encode()


def encode_req(election: str, member: int, blinded: int, signature: bytes) -> str:
    return f"{req_signed_part(election, member, blinded).decode()} {b64e(signature)}"


def encode_token(election: str, member: int, blind_signature: int) -> str:
    return f"{PREFIX} TOKEN {election} {member} {b64e(blind_signature.to_bytes(256, 'big'))}"


def encode_ballot(election: str, option: int, credential: bytes, signature: int) -> str:
    return f"{PREFIX} BALLOT {election} {option} {b64e(credential)} {b64e(signature.to_bytes(256, 'big'))}"


def encode_result(election: str, results_hash: str) -> str:
    return f"{PREFIX} RESULT {election} {results_hash}"


def encode_payout(election: str, option: int, results_hash: str) -> str:
    return f"{PREFIX} PAYOUT {election} {option} {results_hash}"


def _int(text: str, lo: int, hi: int) -> int:
    if not text.isdigit():
        raise MemoError(f"not a number: {text!r}")
    v = int(text)
    if not lo <= v <= hi:
        raise MemoError(f"out of range: {v}")
    return v


def parse(memo: str):
    """Parse a memo. Returns None for memos that are not Club Vote messages; raises MemoError for
    Club Vote messages that are malformed."""
    parts = memo.strip("\x00").strip().split(" ")
    if not parts or parts[0] != PREFIX:
        return None
    if len(parts) < 3:
        raise MemoError("truncated message")
    kind, election = parts[1], parts[2]
    if len(election) != 16:
        raise MemoError("bad election id")
    try:
        if kind == "REQ" and len(parts) == 6:
            return Req(election, _int(parts[3], 0, 9999), int.from_bytes(b64d(parts[4]), "big"), b64d(parts[5]))
        if kind == "TOKEN" and len(parts) == 5:
            return Token(election, _int(parts[3], 0, 9999), int.from_bytes(b64d(parts[4]), "big"))
        if kind == "BALLOT" and len(parts) == 6:
            cred = b64d(parts[4])
            if len(cred) != 32:
                raise MemoError("credential must be 32 bytes")
            return Ballot(election, _int(parts[3], 0, 99), cred, int.from_bytes(b64d(parts[5]), "big"))
        if kind == "RESULT" and len(parts) == 4:
            return Result(election, parts[3])
        if kind == "PAYOUT" and len(parts) == 5:
            return Payout(election, _int(parts[3], 0, 99), parts[4])
    except (ValueError, TypeError) as exc:
        if isinstance(exc, MemoError):
            raise
        raise MemoError(f"bad encoding: {exc}") from exc
    raise MemoError(f"unknown or malformed {kind} message")


def decode_memo_hex(memo_hex: str) -> str:
    raw = bytes.fromhex(memo_hex or "")
    if not raw or raw[0] >= 0xF5:  # ZIP 302: 0xF5..0xFF are not text memos
        return ""
    return raw.rstrip(b"\x00").decode("utf-8", errors="replace")
