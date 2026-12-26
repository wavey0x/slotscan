# Backend analysis architecture

The backend keeps raw transaction evidence separate from contract-specific interpretation.

```text
TransactionTraceExtractor
  receipt + prestate diff + struct logs
              |
              v
StorageJournal
  ordered SSTORE/TSTORE events + frame rollback + authoritative state
              |
              v
TransactionAnalysisService
  SlotResolver (what a slot means) -> prove_word (was it live at that step)
  -> TypeDecoder (what its word holds)
              |
              v
API presenters
  state summary + complete write history + evidence capabilities
```

## Evidence semantics

- Every observed write is retained, including no-ops, restored writes, and reverted writes.
- `effect` is one of `applied`, `noop`, or `reverted`.
- Slot-level `before` and `after` come from the reconciled journal, not the first and last displayed event.
- Unknown pre-write values remain `null`; they are never synthesized as zero.
- `persistent` and `transient` slot namespaces are distinct.
- Capability flags state whether execution order, frame outcomes, per-write old values, and final state are complete.
- Event truncation never changes the authoritative state summary.

## Slot resolution

`SlotResolver` gives a slot a name in only two cases: it lies inside a
compiler-declared variable, or it lies just above a keccak256 root whose
preimage names another resolvable slot. Both cases use the same typed descent
through structs and arrays, so nesting needs no special cases. It returns one
`StorageWord`: the container path plus every declared field that shares the word.

- Preimages come from the trace first, then from hashes the compiler folds into
  constants. Key order follows the layout language.
- Elements of dynamic arrays and data words of long strings also need a length
  that covered them at that execution step. If any write to a slot lacks that
  proof, every write to the slot stays raw.
- A slot with neither a declaration nor a preimage stays raw. It is never
  attributed by proximity to a base slot.

## Layout comparison

Comparison covers exact compiler layouts and physical storage shape. It reports
conflicts as facts: it never calls an upgrade or a contract safe, never gives a
score, and is unavailable rather than partial when the analysis is incomplete.

## Persistence

- One local SQLite database stores all reproducible caches. Connections use WAL
  mode, `synchronous=NORMAL`, foreign keys, and a five-second busy timeout.
  This assumes one API process on local storage; revisit the database before
  adding API hosts or sustained concurrent writes.
- Trace artifacts are transaction-scoped and keyed by `(chain_id, tx_hash)`.
- Contract projections are derived and are not duplicated in the trace cache.
- Code, delegation, and proxy state are read from the chain at the requested
  block every time. What verified code resolves to, its source and layout, is
  remembered in memory by `(chain_id, code_address, code_hash)` because no block
  can change it. A restart rebuilds it from the stored sources and artifacts.
  Unverified code and layouts whose compile failed are never remembered.
- Vyper before 0.4 assigns slots in source order, so a transaction shows the
  layout read from the source at once, marked as inferred, while the compiler
  confirms it. Other compiles are waited for, up to `COMPILE_WAIT_SECONDS`.
  A failed compile is not started again for ten minutes.
- An unverified contract may borrow a layout from a verified contract whose code
  hash is identical. The source cache finds those twins, and the layout is used
  only when compiling the source reproduces the deployed bytecode.
- Raw compiler input/output, AST, storage/transient layouts, settings, exact build identifier, and source hashes are retained by fingerprint.
- Trace artifacts and parsed layouts use only the current application shape.
  Incompatible changes invalidate those reproducible caches instead of adding
  payload versions, dual readers, or retained legacy tables.

## Upstream requests

- `Web3Provider` keeps one connection pool per chain. Provider failures become
  typed errors without the endpoint URL, and `app/api/errors.py` maps them to
  status codes: a missing transaction or contract is 404, a failed upstream
  request is 502.
- Contracts in a transaction are resolved by a small worker pool that shares one
  bytecode read per contract and block. Storage owners and the code that ran on
  their behalf are resolved together, not in rounds.
- Sourcify is asked before Etherscan. A contract that neither knew last time is
  asked about at both together, because only both answers can say so again.
- Etherscan calls are paced to what the key allows, and a refused call is asked
  again. Sourcify is left alone for a minute after it refuses one. A provider
  that cannot answer makes a contract unknown, never unverified.
- A typed storage query names the block hash its page was read at. The layouts
  behind recent pages stay in memory, so a query costs one storage read. A
  failed read drops the entry, because the block may have been reorganized.

## Development compatibility policy

SlotScan is pre-launch. Refactors use hard cutovers for application-owned APIs,
routes, caches, and internal names. Version-aware code is reserved for real
input semantics such as compiler eras, EVM behavior, historical chain state,
and external provider protocols.

## Compiler isolation

Compiler processes run with bounded concurrency, input-size and wall-clock limits, and child-process CPU/memory limits where supported. Request-time compiler installation is disabled by default and the installed-version cache is capped when installation is explicitly enabled.

## Verification

```bash
cd backend
venv/bin/python -m unittest discover -s tests -v
ruff check app tests
venv/bin/alembic check
```
