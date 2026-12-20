"""Club member: get an anonymous voting credential, vote, and check that the vote was counted.

  python3 -m clubvote.member --name alice keygen --rpc URL --account 0      # prints roster entry
  python3 -m clubvote.member --name alice register --rpc URL --manifest manifest.json
  python3 -m clubvote.member --name alice vote --rpc URL --manifest manifest.json --option 1
  python3 -m clubvote.member --name alice check --results results.json

Secrets (Ed25519 key, credential, blinding factor) live in ~/.clubvote/<name>.json (mode 0600).
"""

from __future__ import annotations

import argparse
import os
import secrets
import time
from pathlib import Path

from . import crypto
from . import protocol as P
from .common import read_json, say, write_json
from .wallet import Wallet, ZcashRPC, wait_for_height

HOME = Path(os.environ.get("CLUBVOTE_HOME", Path.home() / ".clubvote"))


def state_path(name: str) -> Path:
    return HOME / f"{name}.json"


def load(name: str) -> dict:
    p = state_path(name)
    if not p.exists():
        raise SystemExit(f"no member key for {name}: run keygen first")
    return read_json(p)


def save(name: str, st: dict):
    write_json(state_path(name), st, secret=True)


def cmd_keygen(a):
    wallet = Wallet(ZcashRPC(a.rpc), a.account)
    priv, pub = crypto.new_member_key()
    save(a.name, {"name": a.name, "private_key": priv, "pubkey": pub, "account": a.account, "elections": {}})
    entry = {"name": a.name, "pubkey": pub, "address": wallet.address()}
    if a.roster:
        roster = read_json(a.roster) if Path(a.roster).exists() else {"members": []}
        roster["members"] = [m for m in roster["members"] if m["name"] != a.name] + [entry]
        write_json(a.roster, roster)
    say(a.name, f"created member key {pub[:12]}...")


def _setup(a):
    st = load(a.name)
    m = P.Manifest.from_json(read_json(a.manifest))
    rpc = ZcashRPC(a.rpc)
    return st, m, rpc, Wallet(rpc, st["account"])


def cmd_register(a):
    st, m, rpc, wallet = _setup(a)
    eid = m.election_id
    idx = a.as_member if a.as_member is not None else next(
        (i for i, r in enumerate(m.roster) if r["pubkey"] == st["pubkey"]), None)
    if idx is None:
        idx = 0  # not on the roster: try anyway (the club will reject it)
        say(a.name, "warning: my key is not on the roster, trying anyway")
    credential = secrets.token_bytes(32)                 # the anonymous voting credential
    blinded, r = m.blind_key.blind(eid, credential)     # the club will only ever see `blinded`
    sig = crypto.ed_sign(st["private_key"], P.req_signed_part(eid, idx, blinded))
    memo = P.encode_req(eid, idx, blinded, sig)
    st["elections"][eid] = {"member": idx, "credential": crypto.b64e(credential), "r": hex(r), "votes": []}
    save(a.name, st)
    txid = wallet.send([(m.ballot_box, 0, memo)])
    say(a.name, f"asked for a blind credential as member #{idx} (memo {len(memo.encode())} B), tx {txid[:16]}...",
        event="req", txid=txid)


def _wait_token(st, m, wallet, name, timeout):
    eid = m.election_id
    e = st["elections"][eid]
    if e.get("signature"):
        return int(e["signature"], 16)
    deadline = time.time() + timeout
    key = m.blind_key
    credential = crypto.b64d(e["credential"])
    while time.time() < deadline:
        for note in wallet.notes():
            try:
                msg = P.parse(note.memo)
            except P.MemoError:
                continue
            if isinstance(msg, P.Token) and msg.election == eid and msg.member == e["member"]:
                sig = key.unblind(msg.blind_signature, int(e["r"], 16))
                if key.verify(eid, credential, sig):     # anyone could send a fake TOKEN memo; only a valid one counts
                    e["signature"] = hex(sig)
                    save(name, st)
                    say(name, f"received blind signature, unblinded it: credential {e['credential'][:10]}... is valid",
                        event="token")
                    return sig
                say(name, "ignored a TOKEN memo that does not verify against the club key")
        time.sleep(1)
    raise SystemExit("no credential received")


def cmd_vote(a):
    st, m, rpc, wallet = _setup(a)
    eid = m.election_id
    if eid not in st["elections"]:
        raise SystemExit("not registered for this vote")
    e = st["elections"][eid]
    if a.forge:
        credential, sig = secrets.token_bytes(32), secrets.randbelow(m.blind_key.n)
        say(a.name, "forging a credential without the club's signature")
    else:
        sig = _wait_token(st, m, wallet, a.name, a.timeout)
        credential = crypto.b64d(e["credential"])
    if rpc.height() < m.registration_ends + a.delay:
        say(a.name, f"waiting for voting to open (block {m.registration_ends + 1})")
        wait_for_height(rpc, m.registration_ends + a.delay)
    memo = P.encode_ballot(eid, a.option, credential, sig)
    txid = wallet.send([(m.ballot_box, 0, memo)])
    e["votes"].append({"option": a.option, "txid": txid})
    save(a.name, st)
    say(a.name, f"cast shielded ballot \"{m.options[a.option]}\" with credential {crypto.b64e(credential)[:10]}..., "
                f"tx {txid[:16]}...", event="vote", txid=txid, option=a.option)


def cmd_check(a):
    st = load(a.name)
    doc = read_json(a.results)
    e = st["elections"].get(doc["election_id"])
    if not e:
        raise SystemExit("not registered for this vote")
    mine = [b for b in doc["ballots"] if b["credential"] == e["credential"]]
    if mine:
        b = mine[0]
        say(a.name, f"my ballot is in the published results: \"{doc['options'][b['option']]}\" in block {b['height']}",
            event="check_ok")
    else:
        say(a.name, "my ballot is NOT in the published results", event="check_missing")
        raise SystemExit(1)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="clubvote.member")
    ap.add_argument("--name", required=True)
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen")
    k.add_argument("--rpc", required=True)
    k.add_argument("--account", type=int, default=0)
    k.add_argument("--roster", help="add my entry to this roster file")
    r = sub.add_parser("register")
    r.add_argument("--rpc", required=True)
    r.add_argument("--manifest", required=True)
    r.add_argument("--as-member", type=int, help="(demo) claim another roster slot")
    v = sub.add_parser("vote")
    v.add_argument("--rpc", required=True)
    v.add_argument("--manifest", required=True)
    v.add_argument("--option", type=int, required=True)
    v.add_argument("--delay", type=int, default=1, help="blocks to wait after voting opens (breaks timing links)")
    v.add_argument("--timeout", type=float, default=600)
    v.add_argument("--forge", action="store_true", help="(demo) send a ballot with a forged credential")
    c = sub.add_parser("check")
    c.add_argument("--results", required=True)
    a = ap.parse_args(argv)
    {"keygen": cmd_keygen, "register": cmd_register, "vote": cmd_vote, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
