#!/usr/bin/env bash
# Start a private Zcash regtest network with four separate zcashd nodes/wallets:
#   miner    produces blocks, acts as the faucet          RPC 127.0.0.1:18462
#   club     the club's ballot box (organizer wallet)     RPC 127.0.0.1:18432
#   members  member wallets (one account per member)      RPC 127.0.0.1:18442
#   auditor  watch-only node with the ballot box's viewing key   RPC 127.0.0.1:18452
# All network upgrades up to NU6.1 are active from block 1, so Orchard works.
# The RPC password below is a placeholder for this throwaway local chain only.
set -euo pipefail
IMAGE=${ZCASHD_IMAGE:-electriccoinco/zcashd:v6.20.0}
ROOT=${CLUBVOTE_REGTEST_DIR:-$HOME/.clubvote-regtest}
NET=clubvote-net
NODES="miner club members auditor"

docker network inspect $NET >/dev/null 2>&1 || docker network create $NET >/dev/null

start_node() {
  local name=$1 port=$2
  docker rm -f "clubvote-$name" >/dev/null 2>&1 || true
  rm -rf "$ROOT/$name" && mkdir -p "$ROOT/$name"
  cat > "$ROOT/$name/zcash.conf" <<CONF
regtest=1
server=1
rpcuser=clubvote
rpcpassword=regtest-only
rpcallowip=0.0.0.0/0
rpcbind=0.0.0.0
rpcport=18232
listen=1
experimentalfeatures=1
i-am-aware-zcashd-will-be-replaced-by-zebrad-and-zallet-in-2025=1
nuparams=5ba81b19:1
nuparams=76b809bb:1
nuparams=2bb40e60:1
nuparams=f5b9230b:1
nuparams=e9ff75a6:1
nuparams=c2d6d0b4:1
nuparams=c8e71055:1
nuparams=4dec4df0:1
CONF
  for peer in $NODES; do
    [ "$peer" != "$name" ] && echo "addnode=clubvote-$peer:18344" >> "$ROOT/$name/zcash.conf"
  done
  chown -R 2001:2001 "$ROOT/$name" 2>/dev/null || chmod -R a+rwX "$ROOT/$name"
  docker run -d --restart unless-stopped --name "clubvote-$name" --network $NET -p "127.0.0.1:$port:18232" \
    -v "$ROOT/$name:/srv/zcashd/.zcash" --entrypoint zcashd "$IMAGE" -printtoconsole >/dev/null
}

# The miner starts first so the other nodes find it listening when they connect.
start_node miner 18462
sleep 3
start_node club 18432
start_node members 18442
start_node auditor 18452

for n in $NODES; do
  until docker exec "clubvote-$n" zcash-cli getblockcount >/dev/null 2>&1; do sleep 1; done
done
echo "nodes up"
python3 "$(dirname "$0")/bootstrap.py"
