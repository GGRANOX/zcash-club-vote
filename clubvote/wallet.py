"""Thin zcashd JSON-RPC client.

Club Vote needs only: an Orchard unified address per account, the chain height, the notes an
address received (with memos), sending Orchard outputs with memos, raw blocks (for auditors) and
the address's viewing key. Works with zcashd on regtest, testnet or mainnet.
"""

from __future__ import annotations

import base64
import contextlib
import fcntl
import json
import os
import time
import urllib.error
import urllib.request
from decimal import Decimal

from .protocol import decode_memo_hex
from .tally import Note


class RPCError(RuntimeError):
    pass


@contextlib.contextmanager
def chain_lock():
    """Regtest only. zcashd v6.20 can abort if a block is connected while its wallet is building an
    Orchard transaction. When CLUBVOTE_SEND_LOCK names a lock file, every send and the local miner
    take it, so blocks are never mined in the middle of a send. Testnet/mainnet don't set it."""
    path = os.environ.get("CLUBVOTE_SEND_LOCK")
    if not path:
        yield
        return
    with open(path, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


class ZcashRPC:
    def __init__(self, url: str, user: str | None = None, password: str | None = None, timeout: float = 120):
        self.url = url
        user = user or os.environ.get("CLUBVOTE_RPC_USER", "clubvote")
        password = password or os.environ.get("CLUBVOTE_RPC_PASSWORD", "regtest-only")
        self.auth = base64.b64encode(f"{user}:{password}".encode()).decode()
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # local RPC, no proxy

    def call(self, method: str, *params, retries: int = 30):
        for attempt in range(retries):
            try:
                return self._call(method, *params)
            except (ConnectionError, urllib.error.URLError) as exc:
                if isinstance(exc, urllib.error.HTTPError) or attempt == retries - 1:
                    raise
                time.sleep(2)  # node restarting

    def _call(self, method: str, *params):
        body = json.dumps({"jsonrpc": "1.0", "id": "clubvote", "method": method, "params": list(params)}).encode()
        req = urllib.request.Request(self.url, data=body,
                                     headers={"Authorization": f"Basic {self.auth}", "Content-Type": "text/plain"})
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read(), parse_float=Decimal)
        except urllib.error.HTTPError as exc:
            data = json.loads(exc.read(), parse_float=Decimal)
        if data.get("error"):
            raise RPCError(f"{method}: {data['error'].get('message')}")
        return data["result"]

    def height(self) -> int:
        return int(self.call("getblockcount"))

    def raw_transactions(self, start: int, end: int):
        """Yield {"txid","height","hex"} for every transaction in blocks start..end (inclusive)."""
        for h in range(start, end + 1):
            block = self.call("getblock", self.call("getblockhash", h), 1)
            for txid in block["tx"]:
                yield {"txid": txid, "height": h,
                       "hex": self.call("getrawtransaction", txid, 0, block["hash"])}


class Wallet:
    """One account on a zcashd node, identified by its Orchard-only unified address."""

    def __init__(self, rpc: ZcashRPC, account: int = 0):
        self.rpc = rpc
        self.account = account
        self._address = None

    def address(self) -> str:
        if self._address is None:
            self._address = self.rpc.call("z_getaddressforaccount", self.account, ["orchard"], 0)["address"]
        return self._address

    def height(self) -> int:
        return self.rpc.height()

    def viewing_key(self) -> str:
        return self.rpc.call("z_exportviewingkey", self.address())

    def notes(self, minconf: int = 1) -> list[Note]:
        rows = self.rpc.call("z_listreceivedbyaddress", self.address(), minconf)
        out = []
        for r in rows:
            if r.get("change"):
                continue
            out.append(Note(r["txid"], int(r.get("outindex", 0)), int(r["blockheight"]),
                            decode_memo_hex(r.get("memo", ""))))
        return sorted(out, key=lambda n: (n.height, n.txid, n.index))

    def balance_zat(self, minconf: int = 1) -> int:
        rows = self.rpc.call("z_listunspent", minconf, 9_999_999, False, [self.address()])
        return sum(int(Decimal(str(r["amount"])) * 100_000_000) for r in rows)

    def send(self, outputs: list[tuple[str, int, str]], wait: float = 180, retries: int = 5) -> str:
        """Send Orchard outputs [(address, zatoshis, memo_text)] in one transaction; returns the txid."""
        amounts = []
        for addr, zat, memo in outputs:
            data = memo.encode()
            if len(data) > 512:
                raise ValueError(f"memo too long ({len(data)} bytes)")
            amounts.append({"address": addr, "amount": float(Decimal(zat) / Decimal(100_000_000)), "memo": data.hex()})
        # Notes from our own previous transaction are spendable only once mined, so a quick second send
        # can find no confirmed funds or collide with the pending spend: wait for the next block and retry.
        for attempt in range(retries):
            try:
                return self._send_once(amounts, wait)
            except RPCError as exc:
                transient = any(s in str(exc) for s in ("Insufficient funds", "duplicate-nullifier", "conflict"))
                if not transient or attempt == retries - 1:
                    raise
                wait_for_height(self.rpc, self.rpc.height() + 1)
        raise AssertionError("unreachable")

    def _send_once(self, amounts, wait):
        with chain_lock():
            return self._send_locked(amounts, wait)

    def _send_locked(self, amounts, wait):
        # FullPrivacy: Orchard -> Orchard only; sender, recipient, amount and memo are all encrypted on chain.
        opid = self.rpc.call("z_sendmany", self.address(), amounts, 1, None, "FullPrivacy")
        deadline = time.time() + wait
        while time.time() < deadline:
            res = self.rpc.call("z_getoperationresult", [opid])
            if res:
                if res[0]["status"] == "success":
                    return res[0]["result"]["txid"]
                raise RPCError(f"z_sendmany failed: {res[0].get('error', {}).get('message')}")
            time.sleep(0.5)
        raise RPCError("z_sendmany timed out")

    def wait_mined(self, txid: str, timeout: float = 300):
        deadline = time.time() + timeout
        while time.time() < deadline:
            tx = self.rpc.call("gettransaction", txid)
            if int(tx.get("confirmations", 0)) >= 1:
                return int(self.rpc.call("getblock", tx["blockhash"])["height"])
            time.sleep(1)
        raise RPCError(f"{txid} not mined")


def wait_for_height(rpc: ZcashRPC, height: int, poll: float = 1.0):
    while rpc.height() < height:
        time.sleep(poll)
