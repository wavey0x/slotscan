"""What verified code resolves to, remembered by the code itself.

A layout follows from a contract's source, and the source from its exact
runtime code. Neither depends on the block, so a contract that many
transactions touch is worked out once per process instead of once per block.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Hashable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
import hashlib
import json

from app.models.domain import StorageLayout, VerificationResult
from app.utils.keyed_locks import KeyedLocks

# (chain id, code address, runtime code hash)
CodeIdentity = tuple[int, str, str]

# A parsed layout is small next to its source, but it is not free.
_ENTRY_OVERHEAD_BYTES = 32 * 1024


@dataclass(frozen=True)
class ResolvedCode:
    """One contract's source and layout. Shared, so nobody may change it."""

    verification: VerificationResult | None = None
    # False when the source belongs to a twin with the same code.
    is_verified: bool = False
    layout: StorageLayout | None = None
    compiler_artifact_fingerprint: str | None = None
    layout_provenance: str | None = None
    layout_source_address: str | None = None
    # A failed compile may succeed next time, so its fallback is not kept.
    is_final: bool = True
    # The compile is still running, so the answer will improve by itself.
    is_pending: bool = False


@dataclass(frozen=True)
class EquivalentLayout:
    """A verified contract's layout, proven to fit another contract's code."""

    source_address: str
    layout: StorageLayout
    verification: VerificationResult
    artifact_fingerprint: str
    # Equal for twins that prove the same layout.
    layout_identity: str

    @classmethod
    def build(
        cls,
        *,
        source_address: str,
        layout: StorageLayout,
        verification: VerificationResult,
        artifact_fingerprint: str,
    ) -> EquivalentLayout:
        serialized = json.dumps(layout.to_dict(), sort_keys=True)
        return cls(
            source_address=source_address,
            layout=layout,
            verification=verification,
            artifact_fingerprint=artifact_fingerprint,
            layout_identity=hashlib.sha256(
                f"{artifact_fingerprint}:{serialized}".encode()
            ).hexdigest(),
        )


def code_identity(chain_id: int, address: str, code_hash: str) -> CodeIdentity:
    return chain_id, address.lower(), code_hash.lower()


def _source_bytes(verification: VerificationResult | None) -> int:
    sources = verification.sources if verification else None
    return _ENTRY_OVERHEAD_BYTES + sum(map(len, (sources or {}).values()))


class ResolvedCodeCache:
    """Least-recently-used resolutions, bounded by the source they hold."""

    def __init__(self, max_bytes: int):
        self.max_bytes = max(0, max_bytes)
        self._entries: OrderedDict[
            tuple[str, CodeIdentity],
            tuple[ResolvedCode | EquivalentLayout | None, int],
        ] = OrderedDict()
        self._size_bytes = 0
        self._locks = KeyedLocks()

    @property
    def size_bytes(self) -> int:
        return self._size_bytes

    def hold(self, key: Hashable) -> AbstractAsyncContextManager[None]:
        """Keep two requests from working out the same code side by side."""
        return self._locks.hold(key)

    def get(self, identity: CodeIdentity) -> ResolvedCode | None:
        return self._get(("code", identity))

    def put(self, identity: CodeIdentity, code: ResolvedCode) -> None:
        self._put(("code", identity), code, _source_bytes(code.verification))

    def has_proof(self, twin: CodeIdentity) -> bool:
        return ("twin", twin) in self._entries

    def get_proof(self, twin: CodeIdentity) -> EquivalentLayout | None:
        return self._get(("twin", twin))

    def put_proof(self, twin: CodeIdentity, proof: EquivalentLayout | None) -> None:
        """Remember whether a verified twin's layout fits this exact code."""
        size = _source_bytes(proof.verification if proof else None)
        self._put(("twin", twin), proof, size)

    def _get(self, key):
        entry = self._entries.get(key)
        if entry is None:
            return None
        self._entries.move_to_end(key)
        return entry[0]

    def _put(self, key, value, size: int) -> None:
        previous = self._entries.pop(key, None)
        if previous is not None:
            self._size_bytes -= previous[1]
        if size > self.max_bytes:
            return
        self._entries[key] = (value, size)
        self._size_bytes += size
        while self._size_bytes > self.max_bytes:
            _, (_, evicted) = self._entries.popitem(last=False)
            self._size_bytes -= evicted

