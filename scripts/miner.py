"""Local block producer for the regtest demo: one block every N seconds.

zcashd v6.20 can abort when a block arrives while its wallet is building an Orchard
transaction, so before each block the miner waits until no wallet node has a z_sendmany
operation running, and takes the same lock file as every Club Vote send. Testnet and mainnet do not need this script.
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("CLUBVOTE_SEND_LOCK", "/tmp/clubvote-regtest.lock")
from clubvote.wallet import ZcashRPC, chain_lock  # noqa: E402

interval = float(sys.argv[1]) if len(sys.argv) > 1 else 4
miner = ZcashRPC("http://127.0.0.1:18462")
wallets = [ZcashRPC(f"http://127.0.0.1:{p}") for p in (18432, 18442)]


def busy():
    for w in wallets:
        try:
            if any(op["status"] in ("queued", "executing") for op in w.call("z_getoperationstatus")):
                return True
        except Exception:
            return True
    return False


while True:
    time.sleep(interval)
    quiet = 0
    while quiet < 3:
        quiet = 0 if busy() else quiet + 1
        time.sleep(0.15)
    with chain_lock():  # never in the middle of a wallet send (see clubvote/wallet.py)
        miner.call("generate", 1)
        tip = miner.call("getblockcount")
        for _ in range(100):  # hold the lock until every wallet node has connected the new block
            try:
                if all(w.call("getblockcount") >= tip for w in wallets):
                    break
            except Exception:
                pass
            time.sleep(0.05)
        time.sleep(1.0)  # the wallet updates its Orchard anchor a moment after the tip moves
    print(f"[miner {time.strftime('%H:%M:%S')}] block {miner.call('getblockcount')}", flush=True)
