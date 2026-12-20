"""Club organizer: creates a vote, hands out anonymous voting credentials, publishes results.

  python3 -m clubvote.organizer create --rpc URL --out elections/spring --roster roster.json \
      --title ... --question ... --option A --option B --registration-blocks 12 --voting-blocks 12
  python3 -m clubvote.organizer run --rpc URL --election elections/spring
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from . import protocol as P
from . import tally
from .common import derive_uivk, read_json, say, write_json
from .crypto import BlindSigner
from .wallet import Wallet, ZcashRPC


def cmd_create(a):
    out = Path(a.out)
    rpc = ZcashRPC(a.rpc)
    box = Wallet(rpc, a.account)
    signer = BlindSigner.generate()
    write_json(out / "organizer-secret.json", {"blind_key": signer.secret_json(), "account": a.account}, secret=True)
    ufvk = box.viewing_key()
    # Full viewing key: auditors can also check what the box SENT (the budget payout).
    # --viewing-key incoming publishes less: ballots can be recounted, payouts cannot be audited.
    vk = ufvk if a.viewing_key == "full" else derive_uivk(a.network, ufvk)
    h = rpc.height()
    payees = a.payee or None
    m = P.Manifest.create(
        title=a.title, question=a.question, options=a.option, roster=read_json(a.roster)["members"],
        ballot_box=box.address(), blind_key=signer.public(), network=a.network, viewing_key=vk,
        budget_zat=round(a.budget * 100_000_000), payees=payees,
        opens_at=h + 1, registration_ends=h + a.registration_blocks, voting_ends=h + a.registration_blocks + a.voting_blocks,
    )
    write_json(out / "manifest.json", m.to_json())
    say("organizer", f"created vote {m.election_id}: \"{m.title}\"", election=m.election_id)
    say("organizer", f"registration blocks {m.opens_at}-{m.registration_ends}, voting blocks "
                     f"{m.registration_ends + 1}-{m.voting_ends}, {len(m.roster)} members on roster")
    if m.budget:
        say("organizer", f"budget {a.budget} ZEC goes automatically to the winning option's payee")
    say("organizer", f"published manifest + ballot box {a.viewing_key} viewing key ({vk[:22]}...)")


def cmd_run(a):
    d = Path(a.election)
    m = P.Manifest.from_json(read_json(d / "manifest.json"))
    secret = read_json(d / "organizer-secret.json")
    signer = BlindSigner.from_secret_json(secret["blind_key"])
    rpc = ZcashRPC(a.rpc)
    box = Wallet(rpc, secret.get("account", 0))
    ledger_path = d / "organizer-ledger.json"
    ledger = read_json(ledger_path) if ledger_path.exists() else {"tokens_sent": {}, "rejections_logged": [], "result": None}
    eid = m.election_id
    say("organizer", f"ballot box open for vote {eid}, watching shielded notes")
    while True:
        height = rpc.height()
        outcome = tally.count(m, box.notes())

        for r in outcome.rejected:
            key = f"{r['txid']}:{r['index']}"
            if key not in ledger["rejections_logged"]:
                ledger["rejections_logged"].append(key)
                write_json(ledger_path, ledger)
                say("organizer", f"REJECTED {r['kind']} in block {r['height']}: {r['reason']}", event="rejected", **r)

        pending = [(i, reg) for i, reg in sorted(outcome.registrations.items()) if str(i) not in ledger["tokens_sent"]]
        if pending:
            outputs = []
            for i, reg in pending:
                say("organizer", f"{reg['name']} proved roster membership (block {reg['height']}): blind-signing credential",
                    event="registered", member=reg["name"])
                outputs.append((m.roster[i]["address"], 0, P.encode_token(eid, i, signer.sign_blinded(reg["blinded"]))))
            txid = box.send(outputs)
            for i, _ in pending:
                ledger["tokens_sent"][str(i)] = txid
            write_json(ledger_path, ledger)
            say("organizer", f"sent {len(outputs)} blind-signed credential(s) in shielded tx {txid[:16]}...", event="tokens", txid=txid)

        for b in outcome.ballots[len(ledger.setdefault("ballots_logged", [])):]:
            ledger["ballots_logged"].append(b["txid"])
            write_json(ledger_path, ledger)
            say("organizer", f"ballot accepted in block {b['height']}: credential {b['credential'][:10]}... -> "
                             f"\"{m.options[b['option']]}\" (voter unknown)", event="ballot", **b)

        if ledger["result"] is None and height >= m.voting_ends + a.confirmations:
            doc = tally.results_document(m, outcome)
            h = tally.results_hash(doc)
            write_json(d / "results.json", doc)
            outputs = [(box.address(), 0, P.encode_result(eid, h))]
            pay = doc["payout"]
            if pay:
                outputs.append((pay["address"], pay["amount_zat"], P.encode_payout(eid, pay["option"], h)))
            txid = box.send(outputs)
            ledger["result"] = {"hash": h, "txid": txid}
            write_json(ledger_path, ledger)
            say("organizer", "voting closed. Tally: " + ", ".join(f"{k}: {v}" for k, v in doc["tally"].items()),
                event="tally", tally=doc["tally"])
            say("organizer", f"published results.json (sha256 {h[:16]}...) and anchored the hash on chain, tx {txid[:16]}...",
                event="anchored", hash=h, txid=txid)
            if pay:
                say("organizer", f"winner \"{doc['winner']}\": paid {pay['amount_zat'] / 1e8} ZEC to its payee "
                                 f"in the same shielded tx", event="payout", **pay)
            else:
                say("organizer", "no single winner: no automatic payout, the club decides", event="no_payout")
            if a.exit_after_result:
                return
        if a.once:
            return
        time.sleep(a.poll)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="clubvote.organizer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("--rpc", required=True)
    c.add_argument("--account", type=int, default=0)
    c.add_argument("--network", default="regtest", choices=["regtest", "test", "main"])
    c.add_argument("--out", required=True)
    c.add_argument("--roster", required=True, help='JSON {"members": [{"name","pubkey","address"}]}')
    c.add_argument("--title", required=True)
    c.add_argument("--question", required=True)
    c.add_argument("--option", action="append", required=True)
    c.add_argument("--payee", action="append", help="payee address for each --option, in order (with --budget)")
    c.add_argument("--budget", type=float, default=0, help="ZEC paid automatically to the winning option's payee")
    c.add_argument("--viewing-key", choices=["full", "incoming"], default="full")
    c.add_argument("--registration-blocks", type=int, default=12)
    c.add_argument("--voting-blocks", type=int, default=12)
    r = sub.add_parser("run")
    r.add_argument("--rpc", required=True)
    r.add_argument("--election", required=True)
    r.add_argument("--poll", type=float, default=2)
    r.add_argument("--confirmations", type=int, default=1)
    r.add_argument("--once", action="store_true")
    r.add_argument("--exit-after-result", action="store_true")
    a = ap.parse_args(argv)
    {"create": cmd_create, "run": cmd_run}[a.cmd](a)


if __name__ == "__main__":
    main()
