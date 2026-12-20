"""Show what anyone watching the chain learns about a Club Vote transaction: nearly nothing."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from clubvote.wallet import ZcashRPC  # noqa: E402

rpc = ZcashRPC(sys.argv[1])
txid, height = sys.argv[2], int(sys.argv[3])
raw = rpc.call("getrawtransaction", txid, 1, rpc.call("getblockhash", height))
o = raw.get("orchard", {})
print(f"Public view of ballot tx {txid}")
print(f"  block height          {height}")
print(f"  transparent inputs    {len(raw.get('vin', []))}")
print(f"  transparent outputs   {len(raw.get('vout', []))}")
print(f"  sapling spends/outs   {len(raw.get('vShieldedSpend', []))}/{len(raw.get('vShieldedOutput', []))}")
print(f"  orchard actions       {len(o.get('actions', []))}  (each: nullifier, commitment, 580-byte ciphertext)")
print(f"  orchard value balance {o.get('valueBalance')} (the fee)")
print("  sender, recipient, amount, memo: encrypted")
