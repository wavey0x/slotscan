# reth-slotscan

`reth-slotscan` is SlotScan's downstream Reth full-node binary. It compiles the
upstream Reth crates at the pinned commit and adds one in-process
`slotscan_traceTransaction` RPC method backed by a native evm2 inspector.

It is not a sidecar and does not maintain a modified Reth source tree. Run this
binary in place of the stock `reth` executable, using the same compatible data
directory and normal Reth CLI flags. Never run stock Reth and `reth-slotscan`
against the same data directory at the same time.

The custom binary is possible without editing an upstream checkout because
Reth exposes its node builder, RPC registry, trace semaphore, canonical
transaction replay, and evm2 inspector hooks as public Rust APIs. This crate
links those upstream crates at one exact commit and adds a module at the
supported extension seam. `src/reth_adapter.rs` and `src/inspector.rs` are the
version-sensitive bridge.

## Performance model

The former backend path made two traces. Each independently replayed all
earlier transactions in the block, and each executed the target transaction;
one target execution also paid per-opcode JavaScript callback and serialization
cost.

The native path performs one prefix replay and one target execution. During
that target execution the Rust inspector records every ordered `SSTORE`,
`TSTORE`, and relevant `KECCAK256`, while Reth's normal trace builder produces
the prestate diff from the same result. This removes one prefix replay, one
target execution, JavaScript dispatch, and one RPC round trip without dropping
intermediary, no-op, restored, transient, or reverted writes.

## Build

The declared Rust toolchain is installed automatically by `rustup`:

```sh
cargo build --locked --profile maxperf --features production
```

The executable is `target/maxperf/reth-slotscan`. Reth's build helper records
the SlotScan checkout, timestamp, target and features. The embedded Reth
version comes from the linked library and the commit comes from the pinned
dependency. The release check verifies both identities and the Cargo profile
before packaging.

Releases are built natively on GitHub's Ubuntu runner without Docker and
package this executable as a single top-level file named `reth`. The tag and
artifact use the downstream version derived from the embedded Reth release, for
example:

```text
reth-v2.12.1-slotscan.1
reth-v2.12.1-slotscan.1-x86_64-unknown-linux-gnu.tar.gz
```

## RPC

```text
slotscan_traceTransaction(transaction_hash, limits)
```

The required `limits` object uses camel-case fields:

```json
{
  "maxSteps": 5000000,
  "maxWrites": 10000,
  "maxSha3Operations": 20000,
  "maxPreimageBytes": 5242880,
  "maxObservedStorage": 100000
}
```

These values cannot exceed the binary's hard collection ceilings. Collection
overflow never interrupts EVM execution: detailed evidence is discarded,
`degradedReason` becomes `trace_limit`, and the authoritative prestate diff is
still returned.

The method obeys Reth's standard `--rpc.max-tracing-requests` semaphore. Keep
the ordinary Reth HTTP namespaces enabled as usual; the binary only adds the
`slotscan` namespace.

## Validation

```sh
cargo fmt --check
cargo check --locked --features production
cargo test --locked --features production
cargo clippy --locked --all-targets --features production -- -D warnings
```

The Rust suite executes synthetic bytecode through evm2 for ordered old values,
delegate/callcode ownership, nested and root rollback, create/create2,
transient storage, EIP-7702 attribution, SHA3 capture, and collection limits.
The release smoke test starts a disposable dev chain with one known contract.
It simulates and mines a write that changes slot zero from 5 to 9, then checks
the original value, write and code address in the JavaScript and native traces.
Run it against a local production-feature build with
`../scripts/smoke-reth-slotscan.sh target/debug/reth-slotscan`.

The smoke test, benchmark and gated conformance tests share
`backend/tests/reth_js_oracle.js`. The script takes its limits through
`tracerConfig` and passes address and slot buffers to the tracer database.
It serves only as a reference for tests. The backend uses the native RPC.
Run the provider checks against the candidate node with `RPC_URL_1` set.

```sh
cd ../backend
RUN_RETH_TRACER_CONFORMANCE=1 RUN_RETH_STORAGE_CONFORMANCE=1 venv/bin/python \
  -m unittest tests.test_reth_tracer_conformance tests.test_reth_storage_conformance -v
```

For the manual release gate, stay in `backend/` and run the pinned transaction
corpus against the custom node. The benchmark alternates the reference and
native paths by round, checks exact semantic parity, and omits the RPC URL
from its output.

```sh
SLOTSCAN_BENCH_RPC_URL=http://127.0.0.1:8545 \
  venv/bin/python -m scripts.benchmark_native_trace \
  --rounds 10
```

Adopt only when the semantic suite is exact and the report shows at least 25%
lower p50 trace latency than the interleaved legacy path for representative
cases. Timing thresholds intentionally do not run in CI.

## Reth upgrades

The `Build SlotScan Reth` workflow accepts a stable upstream tag such as
`v2.12.1`. To check a new release locally, run
`scripts/update-reth.sh v2.12.1` from the repository root and review the
result before building.

1. The updater resolves the tag to a commit. Reth's node crates, its build
   helper and its bundled `jsonrpsee` all come from that commit. Alloy and
   evm2 use the registry versions in Reth's lockfile.
2. When the revision changes, Cargo starts from that upstream lockfile so
   related crates resolve together. Repeating the same revision runs Cargo
   with `--locked`. A changed dependency layout stops the update for review.
3. The workflow checks the generated files and commits any pin changes.
   `scripts/build-reth.sh` runs tests and lint checks, builds with the
   `maxperf` profile, verifies both version and commit pairs, and smoke-tests
   ordinary Reth RPC and `slotscan_traceTransaction`.
4. The workflow publishes the source, tag and archive. An existing release is
   a successful no-op. Installation is a separate operator action.

The `eth-node upgrade` command can dispatch the workflow for a missing release
and verify the resulting archive. Review the host plan after the build.

Before adopting a new upstream release, review changes around
`spawn_trace_transaction_in_block_with_inspector`, evm2 inspector/journal
hooks, and `GethTraceBuilder::geth_prestate_traces`, then re-run the manual
interleaved performance benchmark.

Do not support multiple Reth releases in one build. If one of those public
seams changes, adapt `src/main.rs` or `src/reth_adapter.rs`. If a required seam
disappears, propose a small upstream extension point before considering copied
replay internals or a maintained source fork.
