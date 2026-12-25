"""Resolve storage slots to the exact paths a layout declares there.

A persistent slot has a source-level meaning in exactly two cases:

1. it lies inside a compiler-declared variable, or
2. it lies just above a keccak256 root whose preimage names another resolvable
   slot: a mapping entry, or the data of a dynamic array, string, or bytes.

Both cases end in the same typed descent through structs and arrays, so every
combination of nesting resolves through one code path. Nothing here guesses: a
slot without a declared location or a preimage stays unresolved.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from itertools import accumulate
import re

from web3 import Web3

from app.models.domain import (
    MappingKey,
    StorageLayout,
    StorageType,
    StorageVariable,
    StorageWord,
    WordField,
)
from app.services.layout_index import ArrayPacking, array_packing
from app.services.storage_rules import scalar_type
from app.services.tracer.preimage_index import PreimageIndex
from app.utils.vyper import LEGACY_HASHED_STORAGE

# Two unrelated keccak outputs never land this close together, so a slot within
# this distance of a known root belongs to that root's data.
_MAX_ROOT_DISTANCE = 2**128
_MAX_NESTING = 32
_MAX_STATIC_ROOTS = 1024
_VYPER_BYTES = re.compile(r"^(String|Bytes)\[(\d+)\]$")


@dataclass(frozen=True)
class _Place:
    """A typed value and the absolute slot where it starts."""

    variable: StorageVariable
    type_info: StorageType
    slot: int
    path: str
    offset: int = 0
    size: int = 32
    struct: StorageType | None = None
    struct_field: str | None = None
    keys: tuple[MappingKey, ...] = ()
    mapping_base_slot: int | None = None
    array_index: int | None = None
    hashed: bool = False
    length_slot: int | None = None
    length_index: int | None = None

    def word(self, kind: str, **overrides) -> StorageWord:
        values = {
            "path": self.path,
            "struct": self.struct,
            "struct_field": self.struct_field,
            **overrides,
        }
        return StorageWord(
            kind=kind,
            variable=self.variable,
            type_info=self.type_info,
            keys=self.keys,
            mapping_base_slot=self.mapping_base_slot,
            array_index=self.array_index,
            hashed=self.hashed,
            length_slot=self.length_slot,
            length_index=self.length_index,
            **values,
        )


# A resolved word plus the place that anchors it, which is where any further
# hash of this slot continues from.
_Located = tuple[StorageWord, _Place]


@dataclass(frozen=True)
class _Region:
    """Data that starts at a keccak256 root."""

    kind: str  # "value", "elements", "bytes", or "legacy"
    place: _Place


@dataclass(frozen=True)
class _Declaration:
    variable: StorageVariable
    type_info: StorageType
    end_slot: int
    order: int


class SlotResolver:
    """Resolve slots for one layout against one set of keccak256 preimages."""

    def __init__(
        self,
        layout: StorageLayout,
        preimages: PreimageIndex | None = None,
        *,
        constant_preimages: Callable[[], Mapping[str, str]] | None = None,
    ):
        self.layout = layout
        self._preimages = preimages or PreimageIndex({})
        self._constant_preimages = constant_preimages
        self._vyper = (layout.language or "").lower() == "vyper"
        self._legacy = layout.storage_scheme == LEGACY_HASHED_STORAGE
        self._types: dict[str, StorageType | None] = {}
        self._words: dict[int, StorageWord | None] = {}
        self._regions: dict[int, _Region | None] = {}
        self._folded: tuple[PreimageIndex, ...] | None = None
        self._declarations = sorted(
            (
                self._declare(variable, order)
                for order, variable in enumerate(layout.variables)
            ),
            key=lambda item: (item.variable.slot, item.order),
        )
        self._starts = [item.variable.slot for item in self._declarations]
        # Furthest end among this and all earlier declarations, so a lookup can
        # stop walking back as soon as nothing earlier can reach the slot.
        self._reach = list(accumulate((d.end_slot for d in self._declarations), max))

    def resolve(self, slot: int) -> StorageWord | None:
        """Describe one slot, or return None when nothing proves its meaning.

        A word with ``length_slot`` set is only proven while it sits inside the
        length held there; ``evidence.prove_word`` checks that per write.
        """
        if slot not in self._words:
            located = self._locate(slot, 0)
            word = located[0] if located else None
            if self._legacy and word and word.kind in {"mapping", "opaque"}:
                # These locations only seed another hash; nothing is stored.
                word = None
            self._words[slot] = word
        return self._words[slot]

    def is_mapping(self, slot: int) -> bool:
        """Whether the layout anchors a mapping at this exact slot."""
        located = self._locate(slot, 0)
        return bool(located and located[0].kind == "mapping")

    @property
    def declared_end(self) -> int:
        return self._reach[-1] if self._reach else 0

    # -- Slot to word -------------------------------------------------------

    def _locate(self, slot: int, depth: int) -> _Located | None:
        declared = self._declared_at(slot)
        if declared:
            return self._declared_word(declared, slot)
        if depth >= _MAX_NESTING:
            return None
        for preimages in self._preimage_layers():
            root = preimages.nearest(slot)
            if root is None or slot - root >= _MAX_ROOT_DISTANCE:
                continue
            region = self._region(root, preimages, depth)
            located = self._region_word(region, root, slot) if region else None
            if located:
                return located
        return None

    def _declared_at(self, slot: int) -> list[_Declaration]:
        """Return declarations covering a slot, closest start first.

        Vyper's rounded allocation can place a variable inside the nominal end
        of a huge array before it, so the closest declaration is the real one.
        """
        found = []
        for position in range(bisect_right(self._starts, slot) - 1, -1, -1):
            if self._reach[position] <= slot:
                break
            if slot < self._declarations[position].end_slot:
                found.append(self._declarations[position])
        return sorted(found, key=lambda item: (-item.variable.slot, item.order))

    def _declared_word(self, declared: list[_Declaration], slot: int) -> _Located:
        sharing = sorted(
            (
                item
                for item in declared
                if item.variable.slot == slot and self._is_scalar(item.type_info)
            ),
            key=lambda item: item.variable.offset,
        )
        if len(sharing) > 1:
            fields = tuple(
                self._field(
                    item.variable.name,
                    item.type_info,
                    item.variable.offset,
                    item.variable.size,
                )
                for item in sharing
            )
            place = self._declared_place(sharing[0])
            return place.word("packed", path=None, fields=fields), place
        place = self._declared_place(declared[0])
        return self._descend(place, slot) or (place.word("opaque"), place)

    @staticmethod
    def _declared_place(declaration: _Declaration) -> _Place:
        variable = declaration.variable
        return _Place(
            variable=variable,
            type_info=declaration.type_info,
            slot=variable.slot,
            path=variable.name,
            offset=variable.offset,
            size=variable.size,
        )

    # -- Keccak roots -------------------------------------------------------

    def _preimage_layers(self) -> Iterator[PreimageIndex]:
        """Yield observed preimages, then hashes the compiler precomputed."""
        yield self._preimages
        if self._folded is None:
            constants = self._constant_preimages() if self._constant_preimages else None
            self._folded = (
                PreimageIndex(self._static_roots()),
                PreimageIndex.from_hex(constants),
            )
        yield from self._folded

    def _static_roots(self) -> dict[int, bytes]:
        """Hash the fixed slots of dynamic data, which solc folds to constants."""
        roots: dict[int, bytes] = {}
        if self._vyper:
            return roots

        def visit(type_info: StorageType, slot: int) -> None:
            if len(roots) >= _MAX_STATIC_ROOTS:
                return
            if self._is_dynamic_array(type_info) or self._is_bytes(type_info):
                word = slot.to_bytes(32, "big")
                roots[int.from_bytes(Web3.keccak(word), "big")] = word
            elif type_info.members:
                for member in type_info.members:
                    visit(self._declared_type(member), slot + member.slot)
            elif self._is_static_array(type_info):
                element = self._element_type(type_info)
                if self._is_scalar(element) or element.encoding == "mapping":
                    return
                stride = self._span(element)
                for index in range(min(type_info.array_length, _MAX_STATIC_ROOTS)):
                    visit(element, slot + index * stride)

        for declaration in self._declarations:
            visit(declaration.type_info, declaration.variable.slot)
        return roots

    def _region(
        self,
        root: int,
        preimages: PreimageIndex,
        depth: int,
    ) -> _Region | None:
        if root not in self._regions:
            self._regions[root] = None  # Stops malformed, cyclic preimages.
            self._regions[root] = self._build_region(root, preimages.get(root), depth)
        return self._regions[root]

    def _build_region(
        self,
        root: int,
        preimage: bytes | None,
        depth: int,
    ) -> _Region | None:
        if preimage is None or len(preimage) < 32:
            return None
        if len(preimage) == 32:
            parent = self._locate(int.from_bytes(preimage, "big"), depth + 1)
            if parent is None:
                return None
            word, place = parent
            if self._legacy:
                return _Region("legacy", place) if word.kind == "opaque" else None
            kind = {"length": "elements", "bytes": "bytes"}.get(word.kind)
            return _Region(kind, place) if kind and not self._vyper else None

        # Solidity hashes key ++ slot; Vyper hashes slot ++ key.
        base, key = (
            (preimage[:32], preimage[32:])
            if self._vyper
            else (preimage[-32:], preimage[:-32])
        )
        parent = self._locate(int.from_bytes(base, "big"), depth + 1)
        if parent is None or parent[0].kind != "mapping":
            return None
        place = parent[1]
        mapping_key = self._mapping_key(key, place.type_info.key_type or "")
        if mapping_key is None:
            return None
        value_type = self._known_type(place.type_info.value_type or "unknown")
        return _Region(
            "value",
            _Place(
                variable=place.variable,
                type_info=value_type,
                slot=root,
                path=f"{place.path}[{mapping_key.value}]",
                size=value_type.num_bytes or 32,
                keys=(*place.keys, mapping_key),
                mapping_base_slot=(
                    place.slot
                    if place.mapping_base_slot is None
                    else place.mapping_base_slot
                ),
                hashed=True,
            ),
        )

    def _mapping_key(self, key: bytes, type_id: str) -> MappingKey | None:
        type_info = self._type(type_id)
        label = (type_info.label if type_info else None) or type_id
        dynamic = (scalar_type(label) or ("", 0))[0] in {"string", "bytes"}
        vyper_bytes = _VYPER_BYTES.match(label)
        if vyper_bytes or (self._vyper and dynamic):
            # Vyper hashes string and bytes keys first, so this word is itself
            # a hash and the contents come from its own preimage.
            contents = self._preimages.get(int.from_bytes(key[:32], "big"))
            if len(key) != 32:
                return None
            if contents is None:
                return MappingKey(label, "0x" + key.hex())
            is_text = label.lower().startswith("string")
            return MappingKey(
                label, decode_mapping_key(contents, "string" if is_text else "bytes")
            )
        if len(key) != 32 and not dynamic:
            return None
        width = type_info.num_bytes if type_info else None
        return MappingKey(label, decode_mapping_key(key, label, num_bytes=width))

    def _region_word(self, region: _Region, root: int, slot: int) -> _Located | None:
        place = region.place
        if region.kind == "value":
            return self._descend(place, slot)
        if region.kind == "legacy":
            return self._legacy_child(place, root, slot)
        data = replace(place, slot=root, hashed=True, length_slot=place.slot)
        if region.kind == "bytes":
            return data.word("bytes_data", data_index=slot - root), data
        return self._element_word(data, slot, None, dynamic=True)

    # -- Typed descent ------------------------------------------------------

    def _descend(self, place: _Place, slot: int) -> _Located | None:
        type_info = place.type_info
        offset = slot - place.slot
        if offset < 0:
            return None

        if type_info.encoding == "mapping":
            return (place.word("mapping"), place) if offset == 0 else None
        if self._legacy and not self._is_scalar(type_info):
            # Pre-0.2.13 Vyper gives every composite one salt slot and hashes
            # its way to the contents.
            return (place.word("opaque"), place) if offset == 0 else None
        if self._is_bytes(type_info):
            return self._bytes_word(place, offset)
        if self._is_dynamic_array(type_info):
            if offset == 0:
                return place.word("length", path=f"{place.path} (array length)"), place
            if not self._vyper:
                return None
            data = replace(place, slot=place.slot + 1)
            return self._element_word(data, slot, type_info.array_length)
        if self._is_static_array(type_info):
            return self._element_word(place, slot, type_info.array_length)
        if type_info.members:
            return self._struct_word(place, slot)
        if offset == 0 and self._is_scalar(type_info):
            field = self._field(
                place.struct_field or place.path,
                type_info,
                place.offset,
                place.size,
                place.array_index,
            )
            return place.word("value", fields=(field,)), place
        return (place.word("opaque"), place) if offset < self._span(type_info) else None

    def _bytes_word(self, place: _Place, offset: int) -> _Located | None:
        if not self._vyper:
            return (place.word("bytes"), place) if offset == 0 else None
        if offset == 0:
            return place.word("length", path=f"{place.path} (length)"), place
        if offset >= self._span(place.type_info):
            return None
        path = f"{place.path} (data {offset - 1})"
        return place.word("bytes_data", path=path, data_index=offset - 1), place

    def _struct_word(self, place: _Place, slot: int) -> _Located | None:
        struct = place.type_info
        offset = slot - place.slot
        members = [
            (member, member_type)
            for member in struct.members or ()
            if member.slot <= offset
            and offset
            < member.slot
            + self._member_span(member, member_type := self._declared_type(member))
        ]
        if not members:
            return (place.word("opaque"), place) if offset < self._span(struct) else None
        if len(members) > 1:
            members.sort(key=lambda item: item[0].offset)
            fields = tuple(
                self._field(member.name, member_type, member.offset, member.size)
                for member, member_type in members
            )
            word = place.word("packed", struct=struct, struct_field=None, fields=fields)
            return word, place
        member, member_type = members[0]
        child = replace(
            place,
            type_info=member_type,
            slot=place.slot + member.slot,
            path=f"{place.path}.{member.name}",
            offset=member.offset,
            size=member.size,
            struct=struct,
            struct_field=member.name,
        )
        return self._descend(child, slot)

    def _element_word(
        self,
        place: _Place,
        slot: int,
        length: int | None,
        *,
        dynamic: bool = False,
    ) -> _Located | None:
        """Resolve a word of array data that starts at ``place.slot``."""
        element = self._element_type(place.type_info)
        packing = self._packing(element)
        locations = packing.locations_in_slot(place.slot, slot, length=length)
        if not locations:
            return None
        if packing.is_packed:
            fields = tuple(
                self._field(
                    f"[{index}]",
                    element,
                    location.byte_offset,
                    location.byte_size,
                    index,
                )
                for index, location in locations
            )
            word = place.word("packed", struct=None, struct_field=None, fields=fields)
            return word, place
        index, location = locations[0]
        child = replace(
            place,
            type_info=element,
            slot=location.slot,
            path=f"{place.path}[{index}]",
            offset=0,
            size=element.num_bytes or 32,
            struct=None,
            struct_field=None,
            array_index=index,
            length_index=index if dynamic else place.length_index,
        )
        return self._descend(child, slot)

    def _legacy_child(self, parent: _Place, root: int, slot: int) -> _Located | None:
        """Resolve one child of a pre-0.2.13 Vyper composite."""
        type_info = parent.type_info
        offset = slot - root
        if self._is_bytes(type_info):
            return self._bytes_word(replace(parent, slot=root, hashed=True), offset)
        if type_info.members:
            member = next(
                (item for item in type_info.members if item.slot == offset), None
            )
            if member is None:
                return None
            child = replace(
                parent,
                type_info=self._declared_type(member),
                slot=slot,
                path=f"{parent.path}.{member.name}",
                size=member.size,
                struct=type_info,
                struct_field=member.name,
                hashed=True,
            )
        elif type_info.element_type and offset < (type_info.array_length or 0):
            element = self._element_type(type_info)
            child = replace(
                parent,
                type_info=element,
                slot=slot,
                path=f"{parent.path}[{offset}]",
                size=element.num_bytes or 32,
                struct=None,
                struct_field=None,
                array_index=offset,
                hashed=True,
            )
        else:
            return None
        return self._descend(child, slot)

    # -- Types --------------------------------------------------------------

    def _type(self, type_id: str) -> StorageType | None:
        if type_id not in self._types:
            self._types[type_id] = self.layout.get_type(type_id)
        return self._types[type_id]

    def _known_type(
        self,
        type_id: str,
        label: str | None = None,
        num_bytes: int | None = None,
    ) -> StorageType:
        """Return a type, or an unreadable stand-in of the declared width."""
        return self._type(type_id) or StorageType(
            id=type_id,
            label=label or type_id,
            kind="value",
            encoding="inplace",
            num_bytes=num_bytes or 32,
        )

    def _declared_type(self, variable: StorageVariable) -> StorageType:
        return self._known_type(variable.type_id, variable.label, variable.size)

    def _element_type(self, array: StorageType) -> StorageType:
        return self._known_type(array.element_type or "unknown")

    def _field(
        self,
        name: str,
        type_info: StorageType,
        offset: int,
        size: int,
        array_index: int | None = None,
    ) -> WordField:
        size = min(32, size or type_info.num_bytes or 32)
        if self._vyper and (scalar_type(type_info.label) or ("", 0))[0] == "bytesN":
            # Vyper keeps bytesM left-aligned in its own word.
            size = min(32, type_info.num_bytes or size)
            offset = 32 - size
        return WordField(name, type_info, offset, size, array_index)

    def _declare(self, variable: StorageVariable, order: int) -> _Declaration:
        type_info = self._declared_type(variable)
        span = 1 if self._legacy else self._member_span(variable, type_info)
        return _Declaration(variable, type_info, variable.slot + span, order)

    def _member_span(self, variable: StorageVariable, type_info: StorageType) -> int:
        span = self._span(type_info)
        if type_info.encoding == "inplace" and not type_info.element_type:
            # Prefer the declared width when the type could not be described.
            return max(span, _slots(variable.size))
        return span

    def _span(self, type_info: StorageType) -> int:
        """Return how many consecutive slots a type occupies in place."""
        if type_info.encoding == "mapping":
            return 1
        if self._is_bytes(type_info):
            if not self._vyper:
                return 1
            bounded = _VYPER_BYTES.match(type_info.label or "")
            declared = 1 + _slots(int(bounded.group(2))) if bounded else 1
            return max(declared, _slots(type_info.num_bytes))
        if self._is_dynamic_array(type_info):
            if not self._vyper:
                return 1
            element = self._element_type(type_info)
            return 1 + (type_info.array_length or 0) * self._span(element)
        if self._is_static_array(type_info):
            packing = self._packing(self._element_type(type_info))
            return packing.slot_count(type_info.array_length)
        return _slots(type_info.num_bytes)

    def _packing(self, element: StorageType) -> ArrayPacking:
        if self._vyper or not self._is_scalar(element):
            # Vyper gives every element whole slots, as Solidity does for
            # anything that is not a plain value.
            return ArrayPacking(32, 1, self._span(element))
        return array_packing(element)

    def _is_scalar(self, type_info: StorageType) -> bool:
        """Whether a type is one value that can share its word."""
        return (
            type_info.kind not in {"struct", "array", "mapping"}
            and type_info.encoding == "inplace"
            and not type_info.element_type
            and not _VYPER_BYTES.match(type_info.label or "")
            and (type_info.num_bytes or 32) <= 32
        )

    @staticmethod
    def _is_bytes(type_info: StorageType) -> bool:
        return type_info.encoding == "bytes" or bool(
            _VYPER_BYTES.match(type_info.label or "")
        )

    @staticmethod
    def _is_dynamic_array(type_info: StorageType) -> bool:
        return type_info.encoding == "dynamic_array" or bool(
            type_info.element_type
            and type_info.array_length is None
            and (type_info.label or "").endswith("[]")
        )

    @staticmethod
    def _is_static_array(type_info: StorageType) -> bool:
        return bool(
            type_info.encoding == "inplace"
            and type_info.element_type
            and type_info.array_length is not None
        )


def _slots(num_bytes: int | None) -> int:
    return max(1, ((num_bytes or 32) + 31) // 32)


def decode_mapping_key(
    key: bytes,
    type_label: str | None,
    *,
    num_bytes: int | None = None,
) -> str:
    """Format a mapping key by its declared type, or keep the raw word."""
    kind, size = scalar_type(type_label) or (None, 0)
    if kind == "string":
        try:
            return key.decode("utf-8")
        except UnicodeDecodeError:
            return "0x" + key.hex()
    if kind == "bytesN":
        return "0x" + key[:size].hex()
    if kind == "address" or (kind is None and num_bytes == 20 and len(key) == 32):
        # The layout names no underlying type for user-defined value types, but
        # a 20-byte width identifies an address on its own.
        return "0x" + key[-20:].hex()
    if kind == "bool":
        return "true" if any(key) else "false"
    if kind in {"uint", "int"}:
        return str(int.from_bytes(key, "big", signed=kind == "int"))
    return "0x" + key.hex()
