"""Type label utilities for storage layout display."""

import re
from typing import Optional


def strip_type_prefix(label: str) -> str:
    """Strip 't_' prefix from Solidity type identifiers for display.

    Also handles t_ prefixes inside complex types like mapping(t_address,t_uint256).
    """
    if not label:
        return label

    # First strip leading t_
    result = label
    if result.startswith("t_"):
        result = result[2:]

    # Strip t_ inside parentheses (for complex types)
    # e.g., "mapping(t_address,t_uint256)" -> "mapping(address,uint256)"
    result = re.sub(r'\bt_([a-zA-Z])', r'\1', result)

    # Clean up mapping syntax: "mapping(address,uint256)" -> "mapping(address => uint256)"
    # Handle nested mappings too
    def format_mapping(m):
        inner = m.group(1)
        # Split on comma, but be careful with nested mappings
        # Simple case: just key,value
        if '(' not in inner:
            parts = inner.split(',')
            if len(parts) == 2:
                return f"mapping({parts[0].strip()} => {parts[1].strip()})"
        return m.group(0)

    result = re.sub(r'mapping\(([^)]+)\)', format_mapping, result)

    return result


def strip_struct_parent(label: str) -> str:
    """Strip parent contract/interface name from struct labels.

    e.g., "struct GovStaker.RewardData" -> "struct RewardData"
         "struct RewardDistributorMultiEpoch.RewardType[]" -> "struct RewardType[]"
         "mapping(address => struct Parent.Child)" -> "mapping(address => struct Child)"
    """
    if not label:
        return label

    # Handle struct types with parent prefix at the start
    if label.startswith("struct "):
        rest = label[7:]  # Remove "struct " prefix
        # Check for parent.Name pattern
        if "." in rest:
            # Split at last dot to handle nested types, preserve array suffix
            # e.g., "Parent.Child[]" -> "Child[]"
            parts = rest.rsplit(".", 1)
            return f"struct {parts[1]}"
        return label

    # Handle struct references embedded in complex types (mappings, arrays, etc.)
    # e.g., "mapping(address => struct Parent.Child)"
    def replace_struct(match):
        struct_type = match.group(1)  # e.g., "Parent.Child" or "Parent.Child[]"
        if "." in struct_type:
            # Strip parent, preserve suffix (like [])
            parts = struct_type.rsplit(".", 1)
            return f"struct {parts[1]}"
        return match.group(0)  # Return unchanged if no parent

    # Find and replace all "struct Parent.Child" patterns
    result = re.sub(r'struct\s+([A-Za-z0-9_.]+(?:\[\])?)', replace_struct, label)
    return result


def clean_type_label(label: str) -> str:
    """Clean a type label for display: strip t_ prefix and struct parent names."""
    result = strip_type_prefix(label)
    return strip_struct_parent(result)


_CONTRACT_REFERENCE = re.compile(
    r"\b(?:contract|interface)(?:\s+[\w.$]+|\([\w.$]+\)\d*)?(?=$|[^\w])"
)
_TOKEN_INTERFACE = re.compile(r"^I?ERC\d+\w*(?=$|\[)")


def normalize_contract_label(label: str, kind: Optional[str] = None) -> str:
    """Clean a type label and show contract references as the address they store.

    Handles references nested in arrays and mappings, so ``contract CToken[]``
    reads as ``address[]``. ``kind`` is the ``StorageType.kind`` when known.
    """
    if kind == "contract":
        return "address"
    if not label:
        return label
    cleaned = _CONTRACT_REFERENCE.sub("address", clean_type_label(label))
    # Vyper names an interface without any marker.
    return _TOKEN_INTERFACE.sub("address", cleaned)
