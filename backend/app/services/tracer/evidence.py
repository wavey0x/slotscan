"""Step-time evidence that a resolved location was live when it was written."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Mapping
from dataclasses import replace

from app.models.domain import StorageWord

# One slot's proven initial word plus its durable writes as (step, value).
SlotTimeline = tuple[int | None, tuple[tuple[int, int], ...]]


class StepValues:
    """Read any observed slot as of one execution step."""

    def __init__(self, timelines: Mapping[int, SlotTimeline] | None = None):
        self._timelines = timelines or {}

    def before(self, slot: int, step: int) -> int | None:
        timeline = self._timelines.get(slot)
        if timeline is None:
            return None
        initial, writes = timeline
        position = bisect_left(writes, step, key=lambda write: write[0])
        return writes[position - 1][1] if position else initial

    def next_after(self, slot: int, step: int) -> int | None:
        """Return the first durable value written to a slot after one step."""
        timeline = self._timelines.get(slot)
        if timeline is None:
            return None
        writes = timeline[1]
        position = bisect_right(writes, step, key=lambda write: write[0])
        return writes[position][1] if position < len(writes) else None


def prove_word(
    word: StorageWord,
    *,
    old_value: str | None,
    new_value: str,
    step: int,
    values: StepValues,
) -> StorageWord | None:
    """Return the word as proven at one write, or None when it is not.

    Declared locations need nothing more. Dynamic data must also sit inside the
    length its header held at that step, so a stale or foreign slot that merely
    follows an array numerically is never attributed to it.
    """
    if word.length_slot is None:
        return word
    if word.kind == "bytes_data":
        return _prove_bytes_word(word, step, values)

    length = values.before(word.length_slot, step)
    if length is None:
        return None
    if word.length_index is not None:
        return word if word.length_index < length else None

    fields = tuple(
        item
        for item in word.fields
        if item.array_index is not None and item.array_index < length
    )
    if not fields:
        return None
    if old_value is not None and old_value != new_value:
        difference = int(old_value, 16) ^ int(new_value, 16)
        if not any(
            (difference >> (8 * item.offset)) & ((1 << (8 * item.size)) - 1)
            for item in fields
        ):
            return None
    return word if fields == word.fields else replace(word, fields=fields)


def _prove_bytes_word(
    word: StorageWord,
    step: int,
    values: StepValues,
) -> StorageWord | None:
    """Bound long string/bytes data by the header before or after the write."""
    assert word.length_slot is not None and word.data_index is not None
    header = values.before(word.length_slot, step)
    # Solidity may store the contents before it commits the new header.
    for candidate in (header, values.next_after(word.length_slot, step)):
        count = _data_words(candidate)
        if count is not None and word.data_index < count:
            return replace(word, data_count=count)
    # With no header observed at all, only the root word itself is certain.
    return word if header is None and word.data_index == 0 else None


def _data_words(header: int | None) -> int | None:
    """Return how many words a long Solidity string/bytes header declares."""
    if header is None or header & 1 == 0:
        return None
    return ((header - 1) // 2 + 31) // 32
