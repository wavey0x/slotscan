"""Deterministic compiled-layout scalar planning and strict word reads."""

from __future__ import annotations

from dataclasses import dataclass, replace
import re

from web3 import Web3

from app.models.errors import RPCError
from app.services.compiled_layout import (
    CompiledDeclaration,
    CompiledLayout,
    CompiledType,
)
from app.services.decoder import TypeDecoder
from app.services.web3_provider import Web3Provider

_SLOT_COUNT = 2**256
_VYPER_TEXT = re.compile(r"(?:String|Bytes)\[(\d+)\]")


@dataclass(frozen=True)
class CompiledScalarProjection:
    """One compiled-layout value or explicit non-eager status."""

    declaration: CompiledDeclaration
    path: str
    slot: int
    # The word that holds the value, or a text value's header.
    word_slot: int
    byte_offset: int
    byte_size: int
    type_info: CompiledType
    status: str


@dataclass(frozen=True)
class CompiledScalarReadPlan:
    """Bounded initial storage-view work."""

    projections: tuple[CompiledScalarProjection, ...]
    words: tuple[int, ...]


def is_one_word_scalar(type_info: CompiledType | None) -> bool:
    """Return whether a compiled type can be decoded from one storage word."""
    return (
        type_info is not None
        and type_info.encoding == "inplace"
        and type_info.kind in {"value", "contract", "enum"}
        and type_info.array_length is None
        and not type_info.members
        and type_info.num_bytes is not None
        and 0 < type_info.num_bytes <= 32
    )


def hashed_slot(slot: int) -> int:
    return int.from_bytes(Web3.keccak(slot.to_bytes(32, "big")), "big")


def content_slot(layout: CompiledLayout, slot: int) -> int:
    """Return where a struct, fixed array, or Vyper text value keeps its contents.

    Vyper before 0.2.13 gives each of them a single slot, which stays empty, and
    keeps the contents at the hash of that slot. Nested values hash again.
    """
    if layout.storage_rules.array_storage_scheme == "vyper_legacy_hashed":
        return hashed_slot(slot)
    return slot


def is_dynamic_bytes(
    layout: CompiledLayout,
    type_info: CompiledType | None,
) -> bool:
    """Return whether a type is a string or byte array of varying length."""
    if (
        type_info is None
        or type_info.encoding != "bytes"
        or type_info.kind != "value"
        or type_info.members
    ):
        return False
    if layout.storage_rules.array_storage_scheme == "solidity":
        return type_info.num_bytes == 32 and type_info.label.lower() in {
            "bytes",
            "string",
        }
    return _VYPER_TEXT.fullmatch(type_info.label) is not None


@dataclass(frozen=True)
class DynamicBytes:
    """Where a string or byte array is stored, as its header word describes it."""

    header_slot: int
    length: int
    data_slot: int | None  # None when the header word also holds the contents.

    @property
    def data_words(self) -> int:
        return 0 if self.data_slot is None else (self.length + 31) // 32

    def data_slots(self) -> tuple[int, ...]:
        """List the data slots. Bound ``data_words`` first: Solidity's can be huge."""
        return tuple(
            ((self.data_slot or 0) + offset) % _SLOT_COUNT
            for offset in range(self.data_words)
        )

    def regions(self) -> list[dict[str, str | None]]:
        if self.data_slot is None:
            return [storage_region("inline", self.header_slot)]
        regions = [storage_region("length", self.header_slot)]
        if self.data_words:
            regions.append(storage_region("data", self.data_slot, self.data_words))
        return regions

    def contents(self, words: dict[int, str]) -> bytes:
        slots = (self.header_slot,) if self.data_slot is None else self.data_slots()
        return b"".join(bytes.fromhex(words[slot][2:]) for slot in slots)[: self.length]


def locate_dynamic_bytes(
    layout: CompiledLayout,
    type_info: CompiledType,
    header_slot: int,
    header_word: str,
) -> DynamicBytes:
    """Read a text header. Raises ValueError for one no compiler could have written."""
    header = bytes.fromhex(header_word[2:])
    if layout.storage_rules.array_storage_scheme == "solidity":
        length, is_inline = TypeDecoder.inspect_dynamic_bytes_slot(header)
        data_slot = None if is_inline else hashed_slot(header_slot)
        return DynamicBytes(header_slot, length, data_slot)

    declared = _VYPER_TEXT.fullmatch(type_info.label)
    length = int.from_bytes(header, "big")
    if declared is None or length > int(declared[1]):
        raise ValueError(f"Invalid length for {type_info.label}")
    return DynamicBytes(header_slot, length, (header_slot + 1) % _SLOT_COUNT)


def storage_region(
    role: str,
    slot: int,
    slot_count: int | None = 1,
) -> dict[str, str | None]:
    return {
        "role": role,
        "slot": hex(slot % _SLOT_COUNT),
        "slot_count": str(slot_count) if slot_count is not None else None,
    }


def is_materializable_storage_type(
    layout: CompiledLayout,
    type_info: CompiledType | None,
    *,
    stack: tuple[str, ...] = (),
) -> bool:
    """Return whether a bounded query can fully materialize a terminal type."""
    if is_one_word_scalar(type_info) or is_dynamic_bytes(layout, type_info):
        return True
    if (
        type_info is None
        or type_info.kind != "struct"
        or type_info.encoding != "inplace"
        or not type_info.members
        or type_info.num_bytes is None
        or type_info.id in stack
    ):
        return False

    next_stack = stack + (type_info.id,)
    occupied_ranges: list[tuple[int, int]] = []
    struct_words = (type_info.num_bytes + 31) // 32
    hashed = layout.storage_rules.array_storage_scheme == "vyper_legacy_hashed"
    for member in type_info.members:
        member_type = layout.get_type(member.type_id)
        if (
            member_type is None
            or member_type.num_bytes is None
            # Vyper gives a narrow member, such as an address, a word of its own.
            or member.byte_size < member_type.num_bytes
        ):
            return False
        if member_type.kind == "struct" and member.byte_offset != 0:
            return False
        start = member.slot * 32 + member.byte_offset
        # Wide members of an older Vyper struct take one slot and hash onwards.
        end = start + (32 if hashed else member.byte_size)
        if (
            end > struct_words * 32
            or any(
                start < occupied_end and end > occupied_start
                for occupied_start, occupied_end in occupied_ranges
            )
        ):
            return False
        occupied_ranges.append((start, end))
        if not is_materializable_storage_type(
            layout,
            member_type,
            stack=next_stack,
        ):
            return False
    return True


def is_queryable_storage_type(
    layout: CompiledLayout,
    type_info: CompiledType,
) -> bool:
    """Return whether the typed-query endpoint supports this aggregate."""
    current = type_info
    visited: set[str] = set()
    while current.encoding == "mapping" or current.kind == "array":
        if current.id in visited:
            return False
        visited.add(current.id)

        if current.encoding == "mapping":
            next_type_id = current.value_type
        else:
            if (
                current.encoding == "dynamic_array"
                and layout.storage_rules.array_storage_scheme
                == "vyper_legacy_hashed"
            ):
                return False
            next_type_id = current.element_type

        next_type = layout.get_type(next_type_id) if next_type_id else None
        if next_type is None:
            return False
        current = next_type

    return is_materializable_storage_type(layout, current)


def plan_compiled_scalar_reads(
    layout: CompiledLayout,
    *,
    max_words: int = 256,
) -> CompiledScalarReadPlan:
    """Plan direct, packed, and statically known struct-leaf scalars."""
    if max_words < 0:
        raise ValueError("max_words cannot be negative")

    projections: list[CompiledScalarProjection] = []

    def walk(
        declaration: CompiledDeclaration,
        type_id: str,
        path: str,
        slot: int,
        byte_offset: int,
        byte_size: int,
    ) -> None:
        type_info = layout.get_type(type_id)
        if type_info is None:
            return

        if (
            type_info.encoding == "inplace"
            and type_info.kind in {"value", "contract", "enum"}
            and type_info.array_length is None
            and not type_info.members
            and type_info.num_bytes is not None
            and 0 < type_info.num_bytes <= 32
        ):
            projections.append(
                CompiledScalarProjection(
                    declaration=declaration,
                    path=path,
                    slot=slot,
                    word_slot=slot,
                    byte_offset=byte_offset,
                    byte_size=type_info.num_bytes,
                    type_info=type_info,
                    status="pending",
                )
            )
            return

        if is_dynamic_bytes(layout, type_info):
            projections.append(
                CompiledScalarProjection(
                    declaration=declaration,
                    path=path,
                    slot=slot,
                    word_slot=content_slot(layout, slot),
                    byte_offset=byte_offset,
                    byte_size=byte_size,
                    type_info=type_info,
                    status="pending_dynamic",
                )
            )
            return

        if (
            type_info.kind == "struct"
            and type_info.encoding == "inplace"
            and type_info.members
        ):
            base = content_slot(layout, slot)
            for member in type_info.members:
                walk(
                    declaration,
                    member.type_id,
                    f"{path}.{member.name}",
                    (base + member.slot) % _SLOT_COUNT,
                    member.byte_offset,
                    member.byte_size,
                )
            return

        status = (
            "on_demand"
            if is_queryable_storage_type(layout, type_info)
            else "unsupported"
        )
        projections.append(
            CompiledScalarProjection(
                declaration=declaration,
                path=path,
                slot=slot,
                word_slot=slot,
                byte_offset=byte_offset,
                byte_size=byte_size,
                type_info=type_info,
                status=status,
            )
        )

    for declaration in layout.variables:
        walk(
            declaration,
            declaration.type_id,
            declaration.name,
            declaration.slot,
            declaration.byte_offset,
            declaration.byte_size,
        )

    words: list[int] = []
    admitted: set[int] = set()
    bounded: list[CompiledScalarProjection] = []
    for projection in projections:
        if projection.status not in {"pending", "pending_dynamic"}:
            bounded.append(projection)
            continue
        if projection.word_slot not in admitted:
            if len(words) >= max_words:
                bounded.append(replace(projection, status="deferred_budget"))
                continue
            admitted.add(projection.word_slot)
            words.append(projection.word_slot)
        bounded.append(projection)

    return CompiledScalarReadPlan(
        projections=tuple(bounded),
        words=tuple(words),
    )


def _validate_word(slot: int, value: object) -> str:
    if not isinstance(value, str) or not value.startswith("0x"):
        raise RPCError("eth_getStorageValues", f"Slot {slot}: invalid storage word")
    try:
        raw = bytes.fromhex(value[2:])
    except ValueError as exc:
        raise RPCError(
            "eth_getStorageValues",
            f"Slot {slot}: invalid hexadecimal storage word",
        ) from exc
    if len(raw) != 32:
        raise RPCError(
            "eth_getStorageValues",
            f"Slot {slot}: expected 32 bytes, received {len(raw)}",
        )
    return "0x" + raw.hex()


class StorageReader:
    """Read strict, complete storage-word sets without fallback."""

    def __init__(self, web3_provider: Web3Provider):
        self.web3_provider = web3_provider

    async def read_slots(
        self,
        chain_id: int,
        address: str,
        slots: list[int],
        block_number: int | str,
    ) -> dict[int, str]:
        """Read first-seen unique words and reject incomplete results."""
        if not slots:
            return {}

        unique_slots = list(dict.fromkeys(slots))
        try:
            values = await self.web3_provider.get_storage_values(
                chain_id,
                address,
                unique_slots,
                block_number,
            )
        except Exception as exc:
            raise RPCError("eth_getStorageValues", str(exc)) from exc

        if set(values) != set(unique_slots) or len(values) != len(unique_slots):
            raise RPCError(
                "eth_getStorageValues",
                "Response did not contain the complete requested word set",
            )
        return {slot: _validate_word(slot, values[slot]) for slot in unique_slots}
