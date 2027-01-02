#!/usr/bin/env bash
set -Eeuo pipefail

binary="${1:?usage: smoke-reth-slotscan.sh /path/to/reth}"
[[ -x "$binary" ]] || { echo "binary is not executable: $binary" >&2; exit 1; }

tmp="$(mktemp -d)"
pid=""
cleanup() {
  if [[ -n "$pid" ]]; then
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  fi
  rm -rf "$tmp"
}
trap cleanup EXIT

# Give the disposable dev chain a contract that writes 9 to a slot holding 5.
contract=0x2000000000000000000000000000000000000002
"$binary" dump-genesis --chain dev --log.file.max-files 0 | python3 -I -c '
import json, sys
genesis = json.load(sys.stdin)
genesis["alloc"][sys.argv[1]] = {
    "balance": "0x0", "code": "0x600960005500", "storage": {f"0x{0:064x}": f"0x{5:064x}"}
}
json.dump(genesis, sys.stdout)
' "$contract" >"$tmp/dev.json"

printf '%064d\n' 0 >"$tmp/jwt.hex"
RUST_LOG=info "$binary" node \
  --dev \
  --addr 127.0.0.1 \
  --disable-discovery \
  --color never \
  --with-unused-ports \
  --ipcdisable \
  --datadir "$tmp/data" \
  --chain "$tmp/dev.json" \
  --storage.v2 \
  --authrpc.jwtsecret "$tmp/jwt.hex" \
  --authrpc.addr 127.0.0.1 \
  --http \
  --http.addr 127.0.0.1 \
  --http.api eth,net,web3,debug,trace,txpool \
  --rpc.max-blocks-per-filter 0 \
  --log.file.directory "$tmp/logs" \
  >"$tmp/reth.log" 2>&1 &
pid=$!

deadline=$((SECONDS + 120))
rpc_address=""
until [[ -n "$rpc_address" ]]; do
  rpc_address="$(
    grep -F "RPC HTTP server started" "$tmp/reth.log" 2>/dev/null \
      | grep -oE '127\.0\.0\.1:[0-9]+' \
      | tail -n1 \
      || true
  )"
  [[ -n "$rpc_address" ]] && break
  if ! kill -0 "$pid" 2>/dev/null; then
    cat "$tmp/reth.log" >&2
    exit 1
  fi
  (( SECONDS < deadline )) || {
    cat "$tmp/reth.log" >&2
    echo "Reth RPC did not publish its listening address" >&2
    exit 1
  }
  sleep 1
done

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python3 -I - "$rpc_address" "$root/backend/tests/reth_js_oracle.js" "$contract" <<'PY'
from http.client import HTTPConnection
import json
from pathlib import Path
import sys
import time

address, source, contract = sys.argv[1:]
host, port = address.split(":")
if host != "127.0.0.1":
    raise SystemExit("expected a loopback dev node")


def rpc(method, *params, expected_error=None):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    client = HTTPConnection(host, int(port), timeout=10)
    try:
        client.request("POST", "/", body, {"Content-Type": "application/json"})
        reply = json.load(client.getresponse())
    finally:
        client.close()
    assert reply.get("jsonrpc") == "2.0" and reply.get("id") == 1, reply
    if expected_error:
        error = reply["error"]
        assert "result" not in reply and (error["code"], error["message"]) == expected_error, reply
        return
    if "error" in reply:
        raise SystemExit(f"{method} failed: {reply['error']}")
    return reply["result"]


def mine():
    tx = rpc("eth_sendTransaction", {
        "from": rpc("eth_accounts")[0], "to": contract, "chainId": "0x539", "gas": "0x30000",
    })
    for _ in range(100):
        receipt = rpc("eth_getTransactionReceipt", tx)
        if receipt is not None:
            assert receipt["status"] == "0x1", receipt
            return receipt
        time.sleep(0.1)
    raise SystemExit("Reth dev chain did not mine the test transaction")


if rpc("eth_chainId") != "0x539" or rpc("eth_getCode", contract, "latest") != "0x600960005500":
    raise SystemExit("expected the isolated dev chain and test contract")

limits = dict(maxSteps=5000000, maxWrites=10000, maxSha3Operations=20000,
              maxPreimageBytes=5242880, maxObservedStorage=100000)
rpc("slotscan_traceTransaction", "0x" + "0" * 64, limits,
    expected_error=(-32000, "transaction not found"))
options = {"tracer": Path(source).read_text(encoding="utf-8"), "tracerConfig": limits}
preview = rpc("debug_traceCall", {"to": contract}, "latest", options)
receipt = mine()
tx = receipt["transactionHash"]
oracle = rpc("debug_traceTransaction", tx, options)
native = rpc("slotscan_traceTransaction", tx, limits)
slot = "0x" + "0" * 64
for trace in (preview, oracle, native):
    assert trace["stepCount"] == 4 and trace["observedStorageComplete"], trace
    assert trace["observedStorage"] == {contract: {slot: f"0x{5:064x}"}}, trace
    write, = trace["writes"]
    assert (write["opcode"], write["slot"], write["value"]) == ("SSTORE", slot, f"0x{9:064x}"), write
assert oracle["frames"][0]["code_address"] == native["writes"][0]["codeAddress"] == contract
assert native["rootSucceeded"] and native["blockHash"] == receipt["blockHash"]
assert native["transactionHash"] == tx and native["writes"][0]["oldValue"] == f"0x{5:064x}"
print("Dev-chain replay passed for both the JavaScript oracle and the native SlotScan tracer")
PY
