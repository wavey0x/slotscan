"""Collect the keccak256 preimages that explain hashed storage slots."""

import logging
import re

from web3 import Web3

from app.models.domain import StorageLayout
from app.services.storage_rules import scalar_type

logger = logging.getLogger(__name__)

# address constant CRV = 0x...;  IERC20 public immutable CRV = IERC20(0x...);
_CONSTANT_ADDRESS = re.compile(
    r"\b(?:constant|immutable)\s+\w+\s*=\s*(?:\w+\s*\(\s*)?(0x[a-f0-9]{40})\b",
    re.IGNORECASE,
)


class PreimageResolver:
    """Build hash -> preimage lookups for mapping slot decoding."""

    def __init__(self, max_constant_mapping_candidates: int = 10_000):
        self.max_constant_mapping_candidates = max_constant_mapping_candidates

    def build_preimage_lookup(self, sha3_trace: list[dict]) -> dict[str, str]:
        """Rehash every traced SHA3 input, so a preimage is never taken on trust."""
        lookup: dict[str, str] = {}
        for operation in sha3_trace:
            clean = re.sub("0x", "", operation.get("preimage") or "", flags=re.I)
            if len(clean) % 2 or not re.fullmatch(r"[0-9a-fA-F]+", clean):
                continue
            preimage = bytes.fromhex(clean)
            lookup[f"0x{Web3.keccak(preimage).hex()}"] = f"0x{preimage.hex()}"

        logger.debug(
            "Built %s preimages from %s SHA3 operations",
            len(lookup),
            len(sha3_trace),
        )
        return lookup

    def extract_constant_addresses(self, sources: dict[str, str]) -> list[str]:
        """Find address constants declared with a literal value."""
        return sorted(
            {
                address.lower()
                for source in sources.values()
                for address in _CONSTANT_ADDRESS.findall(source)
            }
        )

    def build_constant_preimage_lookup(
        self,
        sources: dict[str, str],
        layout: StorageLayout,
    ) -> dict[str, str]:
        """Hash compile-time constant keys against the layout's address mappings.

        For ``rewardMap[CRV] = 3`` with a constant ``CRV``, solc folds
        ``keccak256(CRV ++ slot)`` into the bytecode, so the trace never shows
        the SHA3 that explains the slot.
        """
        slots = []
        for variable in layout.variables:
            type_info = layout.get_type(variable.type_id)
            if type_info is None or type_info.encoding != "mapping":
                continue
            key_type = layout.get_type(type_info.key_type or "")
            if key_type and scalar_type(key_type.label) == ("address", 20):
                slots.append(variable.slot.to_bytes(32, "big"))
        addresses = self.extract_constant_addresses(sources) if slots else []

        candidate_count = len(addresses) * len(slots)
        if candidate_count > self.max_constant_mapping_candidates:
            logger.warning(
                "Skipping %s constant mapping candidates above configured limit",
                candidate_count,
            )
            return {}
        lookup = {}
        for address in addresses:
            key = bytes.fromhex(address[2:]).rjust(32, b"\x00")
            for slot in slots:
                preimage = key + slot
                lookup[f"0x{Web3.keccak(preimage).hex()}"] = f"0x{preimage.hex()}"
        return lookup
