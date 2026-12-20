"""Create the wallets for the demo and fund them with regtest coins (no real value).

club     node, account 0: the ballot box and club treasury
members  node, accounts 0-4: alice, bob, carol, dave (club members) and mallory (not a member); accounts 5-7: payees for the budget options
auditor  node: no wallet funds at all, it only serves blocks
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from clubvote.wallet import Wallet, ZcashRPC  # noqa: E402

PORTS = {"miner": 18462, "club": 18432, "members": 18442, "auditor": 18452}
MEMBERS = ["alice", "bob", "carol", "dave", "mallory"]
PAYEES = ["travel-agency", "printer-shop", "snack-bar"]  # accounts 5-7: receive the budget, need no funds
rpc = {n: ZcashRPC(f"http://127.0.0.1:{p}") for n, p in PORTS.items()}

for name, want in (("miner", 1), ("club", 1), ("members", len(MEMBERS) + len(PAYEES))):
    while len(rpc[name].call("z_listaccounts")) < want:
        rpc[name].call("z_getnewaccount")

miner = Wallet(rpc["miner"], 0)
club = Wallet(rpc["club"], 0)
members = {n: Wallet(rpc["members"], i) for i, n in enumerate(MEMBERS)}

for _ in range(60):
    if all(len(r.call("getpeerinfo")) >= 3 for r in rpc.values()):
        break
    time.sleep(1)

rpc["miner"].call("generate", 110)
op = rpc["miner"].call("z_shieldcoinbase", "*", miner.address(), None, 100, None, "AllowLinkingAccountAddresses")
while not (res := rpc["miner"].call("z_getoperationresult", [op["opid"]])):
    time.sleep(0.5)
assert res[0]["status"] == "success", res
rpc["miner"].call("generate", 1)
time.sleep(3)
# Three separate payments per wallet, so each one holds several notes and can send
# a few transactions in a row without waiting for its change to confirm.
for round_ in range(3):
    miner.send([(club.address(), 30_000_000, f"faucet: club ballot box float {round_ + 1}")] +
               [(w.address(), 3_000_000, f"faucet: welcome {n} {round_ + 1}") for n, w in members.items()])
    rpc["miner"].call("generate", 1)
    time.sleep(3)
for _ in range(60):  # every node must have the funding block before we go on
    if all(r.height() == rpc["miner"].height() for r in rpc.values()):
        break
    time.sleep(1)
else:
    sys.exit("nodes are not syncing: restart them with `docker restart clubvote-club clubvote-members clubvote-auditor`")
print(f"club    {club.address()[:30]}... {club.balance_zat() / 1e8:.4f} regtest ZEC")
for n, w in members.items():
    print(f"{n:7} {w.address()[:30]}... {w.balance_zat() / 1e8:.4f} regtest ZEC")
