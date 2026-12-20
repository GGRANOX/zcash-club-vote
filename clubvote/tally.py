"""The vote rules, as one pure function.

`count(manifest, notes)` reads every shielded note that reached the ballot box (in chain order)
and decides which registrations and ballots are valid. The organizer runs it to issue credentials
and publish results; an auditor runs the very same rules on notes it decrypted independently with
the ballot box's viewing key. No network or wallet access happens here, so it is fully testable.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import crypto
from . import protocol as P


@dataclass(frozen=True)
class Note:
    """One shielded output received by the ballot box."""
    txid: str
    index: int          # Orchard action index (or zcashd outindex)
    height: int
    memo: str

    @property
    def key(self) -> str:
        return f"{self.txid}:{self.index}"


@dataclass
class Outcome:
    registrations: dict = field(default_factory=dict)   # member# -> {"name", "blinded", "txid", "height"}
    ballots: list = field(default_factory=list)          # accepted, in chain order
    rejected: list = field(default_factory=list)         # {"txid", "height", "kind", "reason"}
    results_anchors: list = field(default_factory=list)  # RESULT memos seen: {"hash", "txid", "height"}
    ignored: int = 0                                     # non Club Vote notes (fees, faucet...)

    def tally(self, manifest: P.Manifest) -> dict:
        counts = {opt: 0 for opt in manifest.options}
        for b in self.ballots:
            counts[manifest.options[b["option"]]] += 1
        return counts


def _reject(out: Outcome, note: Note, kind: str, reason: str):
    out.rejected.append({"txid": note.txid, "index": note.index, "height": note.height, "kind": kind, "reason": reason})


def count(manifest: P.Manifest, notes: list[Note]) -> Outcome:
    eid = manifest.election_id
    key = manifest.blind_key
    roster = manifest.roster
    out = Outcome()
    used_credentials: set[bytes] = set()
    seen: set[str] = set()

    for note in sorted(notes, key=lambda n: (n.height, n.txid, n.index)):
        if note.key in seen:          # the same output listed twice is processed once
            continue
        seen.add(note.key)
        try:
            msg = P.parse(note.memo)
        except P.MemoError as exc:
            _reject(out, note, "?", f"malformed message: {exc}")
            continue
        if msg is None or isinstance(msg, (P.Token, P.Payout)) or msg.election != eid:
            out.ignored += 1    # not a Club Vote message, or one for another vote held with the same ballot box
            continue

        if isinstance(msg, P.Req):
            if not manifest.opens_at <= note.height <= manifest.registration_ends:
                _reject(out, note, "REQ", f"registration is open only in blocks {manifest.opens_at}-{manifest.registration_ends}")
            elif msg.member >= len(roster):
                _reject(out, note, "REQ", "not a member of the roster")
            elif not crypto.ed_verify(roster[msg.member]["pubkey"], P.req_signed_part(eid, msg.member, msg.blinded), msg.signature):
                _reject(out, note, "REQ", "member signature is invalid (not signed by this member)")
            elif msg.member in out.registrations:
                _reject(out, note, "REQ", f"{roster[msg.member]['name']} already received a credential")
            elif not 0 < msg.blinded < key.n:
                _reject(out, note, "REQ", "blinded value out of range")
            else:
                out.registrations[msg.member] = {"name": roster[msg.member]["name"], "blinded": msg.blinded,
                                                 "txid": note.txid, "height": note.height}

        elif isinstance(msg, P.Ballot):
            if note.height <= manifest.registration_ends:
                _reject(out, note, "BALLOT", "too early: voting opens after registration closes")
            elif note.height > manifest.voting_ends:
                _reject(out, note, "BALLOT", f"too late: voting closed at block {manifest.voting_ends}")
            elif msg.option >= len(manifest.options):
                _reject(out, note, "BALLOT", "no such option")
            elif not key.verify(eid, msg.credential, msg.signature):
                _reject(out, note, "BALLOT", "credential is not signed by the club (not an eligible voter)")
            elif msg.credential in used_credentials:
                _reject(out, note, "BALLOT", "credential already used: double vote")
            else:
                used_credentials.add(msg.credential)
                out.ballots.append({"credential": crypto.b64e(msg.credential), "option": msg.option,
                                    "txid": note.txid, "height": note.height})

        elif isinstance(msg, P.Result):
            out.results_anchors.append({"hash": msg.results_hash, "txid": note.txid, "height": note.height})
    return out


def winner(manifest: P.Manifest, outcome: Outcome) -> int | None:
    """Index of the option with strictly the most votes; None on a tie or with no ballots."""
    counts = list(outcome.tally(manifest).values())
    top = max(counts)
    if top == 0 or counts.count(top) > 1:
        return None
    return counts.index(top)


def results_document(manifest: P.Manifest, outcome: Outcome) -> dict:
    """The public results file. Names appear only in the list of who registered, never next to a vote."""
    w = winner(manifest, outcome)
    budget = manifest.budget
    payout = None
    if budget and w is not None:
        payout = {"option": w, "address": budget["payees"][w], "amount_zat": budget["amount_zat"]}
    return {
        "election_id": manifest.election_id,
        "title": manifest.title,
        "question": manifest.data["question"],
        "options": manifest.options,
        "tally": outcome.tally(manifest),
        "winner": None if w is None else manifest.options[w],
        "payout": payout,
        "registered_members": sorted(r["name"] for r in outcome.registrations.values()),
        "eligible_members": len(manifest.roster),
        "ballots": outcome.ballots,
        "rejected": [{k: r[k] for k in ("txid", "height", "kind", "reason")} for r in outcome.rejected],
        "voting_ends": manifest.voting_ends,
    }


def results_hash(doc: dict) -> str:
    return P.sha256_hex(P.canonical(doc))
