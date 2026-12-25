"""Turn decoded storage writes into per-slot API responses."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from web3 import Web3

from app.models.api import (
    MappingParamResponse,
    PackedFieldResponse,
    SlotChangeResponse,
    StorageChangeResponse,
    StructDefinitionResponse,
    StructMemberResponse,
    ValuePair,
    ValuePairDecoded,
)
from app.models.domain import (
    DecodedValue,
    MappingKey,
    StorageChange,
    StorageType,
    StorageWord,
)
from app.services.decoder import TypeDecoder
from app.services.storage_rules import scalar_type
from app.utils.type_labels import clean_type_label, normalize_contract_label

_JS_SAFE_INTEGER = 2**53


def group_changes_by_slot(
    changes: list[StorageChange],
    storage_address: str | None = None,
) -> list[SlotChangeResponse]:
    """Group writes by slot, ordered by when each slot was first written."""
    decoder = TypeDecoder()
    owner = storage_address.lower() if storage_address else None
    by_slot: dict[str, list[StorageChange]] = defaultdict(list)
    for change in sorted(changes, key=lambda item: item.change_index):
        by_slot[change.slot].append(change)
    return [
        _slot_response(slot, writes, owner, decoder)
        for slot, writes in by_slot.items()
    ]


def _slot_response(
    slot: str,
    writes: list[StorageChange],
    owner: str | None,
    decoder: TypeDecoder,
) -> SlotChangeResponse:
    first, last = writes[0], writes[-1]
    before = first.state_initial_value or first.old_value
    after = last.state_final_value or last.new_value
    word = _best_word(writes)
    before_decoded, after_decoded = decoder.decode_write(word, before, after)

    net_changed = before != after if first.state_values_known else None
    path = word.path if word else None
    if word and word.kind == "bytes" and decoder.holds_length(before, after):
        path = f"{path} (length)"

    packed = word is not None and word.kind == "packed"
    label = None
    if word and (path or not packed):
        described = word.fields[0].type_info if word.kind == "value" else word.type_info
        label = normalize_contract_label(described.label, described.kind)

    return SlotChangeResponse(
        slot=slot,
        slot_decimal=str(int(slot, 16)),
        is_static_slot=word is not None and not word.hashed,
        provenance=_provenance(word),
        confidence=word.variable.confidence if word else "unknown",
        namespace=first.namespace,
        net_changed=net_changed,
        classification=_classify(writes, net_changed),
        first_write_step=first.change_index,
        last_write_step=last.change_index,
        event_count=len(writes),
        state_values_known=first.state_values_known,
        variable_name=word.variable.name if word else None,
        variable_path=path,
        resolved_paths=list(
            dict.fromkeys(
                resolved
                for write in writes
                if write.word
                for resolved in write.word.paths
            )
        ),
        type_label=label,
        params=[_param(key) for key in word.keys] if word and word.keys else None,
        mapping_base_slot=word.mapping_base_slot if word else None,
        is_mapping=bool(word and word.keys),
        is_dynamic_array=bool(
            word
            and (
                word.type_info.encoding == "dynamic_array"
                or word.length_index is not None
            )
        ),
        array_index=word.array_index if word else None,
        data_part_index=word.data_index if word else None,
        data_part_count=word.data_count if word else None,
        encoding=word.type_info.encoding if word else None,
        value_type=label if word and word.keys else None,
        before=_value_pair(before, before_decoded),
        after=_value_pair(after, after_decoded),
        packed_fields=(
            _packed_fields(word, before_decoded, after_decoded) if packed else None
        ),
        struct_field=word.struct_field if word else None,
        struct_definition=(
            _struct_definition(word.struct) if word and word.struct else None
        ),
        changes=[
            StorageChangeResponse(
                before=_value_pair(write.old_value, write.old_decoded),
                after=_value_pair(write.new_value, write.new_decoded),
                pc=write.pc,
                step=write.change_index,
                effect=write.effect,
                storage_address=owner,
                code_address=write.code_address,
                changed_value=write.changed_value,
                frame_outcome=write.frame_outcome,
                frame_id=write.frame_id,
                depth=write.depth,
                opcode=write.opcode,
                namespace=write.namespace,
            )
            for write in writes
        ],
    )


def _best_word(writes: list[StorageChange]) -> StorageWord | None:
    """Prefer the write that proves the most about a slot.

    A packed array word gains elements as its array grows, so later writes can
    prove more of the same word than the first one did.
    """
    return max(
        (write.word for write in writes if write.word),
        key=lambda word: (len(word.fields), word.data_count or 0),
        default=None,
    )


def _classify(writes: list[StorageChange], net_changed: bool | None) -> str:
    if net_changed is True:
        return "net_changed"
    if all(write.frame_outcome == "reverted" for write in writes):
        return "reverted_only"
    if net_changed is False and any(
        write.frame_outcome == "applied" and write.changed_value is True
        for write in writes
    ):
        return "restored"
    if all(write.changed_value is False for write in writes):
        return "noop_only"
    return "unchanged" if net_changed is False else "unknown"


def _provenance(word: StorageWord | None) -> str:
    if word is None:
        return "raw"
    if word.variable.provenance != "compiler_layout":
        return word.variable.provenance
    return "runtime_preimage" if word.hashed else "compiler_layout"


def _param(key: MappingKey) -> MappingParamResponse:
    value = key.value
    if scalar_type(key.type_label) == ("address", 20) and len(value) == 42:
        value = Web3.to_checksum_address(value)
    return MappingParamResponse(
        type=normalize_contract_label(key.type_label),
        value=value,
    )


def _packed_fields(
    word: StorageWord,
    before: DecodedValue | None,
    after: DecodedValue | None,
) -> list[PackedFieldResponse]:
    def value(side: DecodedValue | None, name: str) -> ValuePairDecoded:
        return ValuePairDecoded(
            value_decoded=wire_value(side.decoded[name]) if side else None
        )

    return [
        PackedFieldResponse(
            name=item.name,
            type_label=normalize_contract_label(
                item.type_info.label, item.type_info.kind
            ),
            offset=item.offset,
            size=item.size,
            before=value(before, item.name),
            after=value(after, item.name),
        )
        for item in word.fields
    ]


def _struct_definition(struct: StorageType) -> StructDefinitionResponse:
    name = clean_type_label(struct.label).removeprefix("struct ")
    return StructDefinitionResponse(
        name=name,
        members=[
            StructMemberResponse(
                name=member.name,
                type_label=normalize_contract_label(member.label or member.type_id),
                slot_offset=member.slot,
                byte_offset=member.offset,
                size=member.size,
            )
            for member in struct.members or ()
        ],
    )


def _value_pair(encoded: str | None, decoded: DecodedValue | None) -> ValuePair:
    return ValuePair(
        value_encoded=encoded,
        value_decoded=wire_value(decoded.decoded) if decoded else None,
    )


def wire_value(value: Any) -> Any:
    """Send integers beyond JavaScript's safe range as strings."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return str(value) if abs(value) >= _JS_SAFE_INTEGER else value
    if isinstance(value, list):
        return [wire_value(item) for item in value]
    if isinstance(value, dict):
        return {key: wire_value(item) for key, item in value.items()}
    return value
