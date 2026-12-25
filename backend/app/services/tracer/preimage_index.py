"""Ordered lookup of observed keccak256 preimages."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Mapping


class PreimageIndex:
    """Map hashes to preimages and find the closest hash at or below a slot."""

    def __init__(self, preimages: Mapping[int, bytes]):
        self._preimages = dict(preimages)
        self._hashes = sorted(self._preimages)

    @classmethod
    def from_hex(cls, lookup: Mapping[str, str] | None) -> "PreimageIndex":
        # Some RPC clients keep a ``0x`` prefix on every memory fragment they
        # concatenate, so drop all of them rather than only the first.
        return cls(
            {
                int(hashed, 16): bytes.fromhex(preimage.lower().replace("0x", ""))
                for hashed, preimage in (lookup or {}).items()
            }
        )

    def __len__(self) -> int:
        return len(self._hashes)

    def get(self, hashed: int) -> bytes | None:
        return self._preimages.get(hashed)

    def nearest(self, slot: int) -> int | None:
        position = bisect_right(self._hashes, slot)
        return self._hashes[position - 1] if position else None
