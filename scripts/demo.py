"""End-to-end demo on the local regtest network (run scripts/regtest_up.sh first).

Four club members vote on how to spend the club budget. Along the way, three attacks are tried:
a non-member asks for a credential, a member votes twice, and an outsider forges a ballot.
Then an independent auditor recounts from the chain, and a tampered results file is caught.

Writes demo-out/: demo-log.jsonl (every event), manifest.json, results.json, audit.html (+ audit-ru.html,
audit-kk.html), audit.json, results-tampered.json, chain-view.txt
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "demo-out"
CLUB, MEMBERS, AUDITOR, MINER = (f"http://127.0.0.1:{p}" for p in (18432, 18442, 18452, 18462))
ELECTION = OUT / "election"

shutil.rmtree(OUT / "election", ignore_errors=True)
OUT.mkdir(exist_ok=True)
log = OUT / "demo-log.jsonl"
log.unlink(missing_ok=True)
home = Path(os.environ.get("CLUBVOTE_HOME", "/tmp/clubvote-demo-home"))
shutil.rmtree(home, ignore_errors=True)
env = {**os.environ, "CLUBVOTE_SEND_LOCK": "/tmp/clubvote-regtest.lock", "CLUBVOTE_LOG": str(log), "CLUBVOTE_HOME": str(home), "PYTHONPATH": str(ROOT)}


def run(*args, bg=False, expect=0):
    cmd = [sys.executable, "-m", *args]
    if bg:
        return subprocess.Popen(cmd, env=env, cwd=ROOT)
    code = subprocess.run(cmd, env=env, cwd=ROOT).returncode
    if code != expect:
        raise SystemExit(f"step failed (exit {code}): {' '.join(args)}")
    return code


def parallel(*cmds):
    procs = [run(*c, bg=True) for c in cmds]
    return [p.wait() for p in procs]


def stage(text):
    print(f"\n=== {text}", flush=True)
    with open(log, "a") as f:
        f.write(json.dumps({"t": time.time(), "actor": "stage", "text": text}) + "\n")


sys.path.insert(0, str(ROOT))
from clubvote.wallet import Wallet, ZcashRPC, wait_for_height  # noqa: E402

miner = subprocess.Popen([sys.executable, str(ROOT / "scripts/miner.py"), os.environ.get("BLOCK_SECONDS", "3")], env=env)
try:
    stage("1. Members create keys; the club collects a roster")
    roster = ELECTION / "roster.json"
    for i, name in enumerate(["alice", "bob", "carol", "dave"]):
        run("clubvote.member", "--name", name, "keygen", "--rpc", MEMBERS, "--account", str(i), "--roster", str(roster))
    run("clubvote.member", "--name", "mallory", "keygen", "--rpc", MEMBERS, "--account", "4")

    stage("2. Organizer creates the vote, with a budget that follows the result")
    payees = [Wallet(ZcashRPC(MEMBERS), i).address() for i in (5, 6, 7)]
    run("clubvote.organizer", "create", "--rpc", CLUB, "--out", str(ELECTION), "--roster", str(roster),
        "--title", "Robotics Club: spring budget",
        "--question", "What should the club spend its spring budget on?",
        "--option", "Competition travel", "--option", "New 3D printer", "--option", "Weekly workshop snacks",
        "--payee", payees[0], "--payee", payees[1], "--payee", payees[2], "--budget", "0.2",
        "--registration-blocks", "8", "--voting-blocks", "10")
    manifest = str(ELECTION / "manifest.json")
    m = json.loads(Path(manifest).read_text())
    organizer = run("clubvote.organizer", "run", "--rpc", CLUB, "--election", str(ELECTION), "--exit-after-result", bg=True)

    stage("3. Registration: members get blind-signed credentials")
    parallel(*[("clubvote.member", "--name", n, "register", "--rpc", MEMBERS, "--manifest", manifest)
               for n in ("alice", "bob", "carol", "dave")])
    stage("Attack 1: mallory (not on the roster) claims alice's seat")
    run("clubvote.member", "--name", "mallory", "register", "--rpc", MEMBERS, "--manifest", manifest, "--as-member", "0")

    stage("4. Voting: anonymous shielded ballots")
    parallel(("clubvote.member", "--name", "alice", "vote", "--rpc", MEMBERS, "--manifest", manifest, "--option", "1"),
             ("clubvote.member", "--name", "bob", "vote", "--rpc", MEMBERS, "--manifest", manifest, "--option", "0"),
             ("clubvote.member", "--name", "carol", "vote", "--rpc", MEMBERS, "--manifest", manifest, "--option", "1"),
             ("clubvote.member", "--name", "dave", "vote", "--rpc", MEMBERS, "--manifest", manifest, "--option", "2"))
    stage("Attack 2: dave tries to vote a second time")
    run("clubvote.member", "--name", "dave", "vote", "--rpc", MEMBERS, "--manifest", manifest, "--option", "0", "--delay", "0")
    stage("Attack 3: mallory forges a credential")
    run("clubvote.member", "--name", "mallory", "vote", "--rpc", MEMBERS, "--manifest", manifest, "--option", "0",
        "--forge", "--delay", "0")

    stage("5. Voting closes; the organizer tallies, anchors the results and pays the winner")
    organizer.wait()
    result_txid = json.loads((ELECTION / "organizer-ledger.json").read_text())["result"]["txid"]
    Wallet(ZcashRPC(CLUB), 0).wait_mined(result_txid)            # the results + payout tx is in a block
    wait_for_height(ZcashRPC(AUDITOR), ZcashRPC(CLUB).height())   # and the auditor's node has that block
    shutil.copy(ELECTION / "results.json", OUT / "results.json")
    shutil.copy(manifest, OUT / "manifest.json")

    paid = Wallet(ZcashRPC(MEMBERS), 6)
    print(f"printer shop wallet balance: {paid.balance_zat() / 1e8} ZEC")

    stage("6. Alice checks that her own ballot was counted")
    run("clubvote.member", "--name", "alice", "check", "--results", str(OUT / "results.json"))

    stage("7. Independent audit from the chain, using only the viewing key")
    run("clubvote.auditor", "--rpc", AUDITOR, "--manifest", manifest, "--results", str(OUT / "results.json"),
        "--html", str(OUT / "audit.html"), "--json", str(OUT / "audit.json"))
    for lang in ("ru", "kk"):  # the same report in Russian and Kazakh
        run("clubvote.auditor", "--rpc", AUDITOR, "--manifest", manifest, "--results", str(OUT / "results.json"),
            "--html", str(OUT / f"audit-{lang}.html"), "--lang", lang)

    stage("8. A tampered results file is caught")
    bad = json.loads((OUT / "results.json").read_text())
    bad["tally"]["Weekly workshop snacks"] += 2
    (OUT / "results-tampered.json").write_text(json.dumps(bad, indent=2))
    run("clubvote.auditor", "--rpc", AUDITOR, "--manifest", manifest, "--results", str(OUT / "results-tampered.json"), expect=2)

    stage("9. What a chain observer sees")
    subprocess.run([sys.executable, str(ROOT / "scripts/chain_view.py"), AUDITOR, bad["ballots"][0]["txid"], str(bad["ballots"][0]["height"])],
                   env=env, stdout=open(OUT / "chain-view.txt", "w"))
    print((OUT / "chain-view.txt").read_text())
finally:
    miner.terminate()
