"""Transaction tracer for extracting storage changes from transactions."""

import asyncio
from contextlib import asynccontextmanager
from functools import partial
import logging
from dataclasses import asdict, dataclass, replace
from typing import AsyncIterator, Optional

from web3 import Web3

from app.config import Settings
from app.models.domain import (
    StorageChange,
    StorageLayout,
    StorageWord,
    TransactionDiff,
)
from app.repositories.trace_cache import (
    TraceCacheRepository,
    TransactionTraceArtifactData,
)
from app.services.decoder import TypeDecoder
from app.services.web3_provider import Web3Provider
from app.services.tracer.rpc_client import TraceRPCClient
from app.services.tracer.evidence import SlotTimeline, StepValues, prove_word
from app.services.tracer.preimage_index import PreimageIndex
from app.services.tracer.preimage_resolver import PreimageResolver
from app.services.tracer.slot_resolver import SlotResolver
from app.services.layout_index import StorageNamespace
from app.services.tracer.journal import (
    StorageJournal,
    StorageJournalBuilder,
    WriteEffect,
)
from app.services.tracer.extractor import (
    TransactionTraceEvidence,
    TransactionTraceExtractor,
)
from app.services.transaction_receipt import ReceiptIdentity
from app.models.errors import TraceNotAvailableError

logger = logging.getLogger(__name__)

# (slot, value before, value after, program counter, execution step)
RawChange = tuple[str, str | None, str, int | None, int]


@dataclass
class _TraceLockEntry:
    lock: asyncio.Lock
    users: int = 0


class TraceSingleFlight:
    """Application-scoped per-transaction lock registry."""

    def __init__(self):
        self._entries: dict[
            tuple[int, str, ReceiptIdentity],
            _TraceLockEntry,
        ] = {}

    @asynccontextmanager
    async def hold(
        self,
        chain_id: int,
        tx_hash: str,
        receipt: ReceiptIdentity,
    ) -> AsyncIterator[None]:
        key = (chain_id, tx_hash.lower(), receipt)
        entry = self._entries.get(key)
        if entry is None:
            entry = _TraceLockEntry(asyncio.Lock())
            self._entries[key] = entry
        entry.users += 1
        try:
            async with entry.lock:
                yield
        finally:
            entry.users -= 1
            if entry.users == 0 and self._entries.get(key) is entry:
                self._entries.pop(key, None)


class TransactionAnalysisService:
    """Orchestrate transaction evidence, journaling, resolution, and decoding."""

    def __init__(
        self,
        web3_provider: Web3Provider,
        settings: Settings,
        decoder: TypeDecoder,
        trace_cache_repo: Optional[TraceCacheRepository] = None,
        single_flight: TraceSingleFlight | None = None,
    ):
        self.web3_provider = web3_provider
        self.settings = settings
        self.decoder = decoder
        self.trace_cache_repo = trace_cache_repo
        self.single_flight = single_flight or TraceSingleFlight()

        # Composed services
        self.rpc_client = TraceRPCClient(web3_provider, settings)
        self.trace_extractor = TransactionTraceExtractor(self.rpc_client)
        self.preimage_resolver = PreimageResolver(
            settings.max_constant_mapping_candidates
        )
        self.journal_builder = StorageJournalBuilder()

    async def load_trace_artifact(
        self,
        chain_id: int,
        tx_hash: str,
        receipt: dict | None = None,
    ) -> TransactionTraceArtifactData:
        """Load or extract the one contract-agnostic artifact for a transaction."""
        if receipt is None:
            receipt = await self.rpc_client.get_receipt(chain_id, tx_hash)
        receipt_identity = ReceiptIdentity.from_receipt(receipt)
        if self.trace_cache_repo:
            cached = await self.trace_cache_repo.get(
                chain_id,
                tx_hash,
                receipt_identity,
            )
            if cached:
                return cached

            async with self.single_flight.hold(
                chain_id,
                tx_hash,
                receipt_identity,
            ):
                cached = await self.trace_cache_repo.get(
                    chain_id,
                    tx_hash,
                    receipt_identity,
                )
                if cached:
                    return cached
                return await self._extract_trace_artifact(
                    chain_id,
                    tx_hash,
                    receipt,
                    receipt_identity,
                )

        return await self._extract_trace_artifact(
            chain_id,
            tx_hash,
            receipt,
            receipt_identity,
        )

    async def _extract_trace_artifact(
        self,
        chain_id: int,
        tx_hash: str,
        receipt: dict,
        receipt_identity: ReceiptIdentity,
    ) -> TransactionTraceArtifactData:
        logger.info("Trace artifact MISS for %s - executing RPC calls", tx_hash[:10])
        evidence = await self.trace_extractor.extract(
            chain_id,
            tx_hash,
            receipt,
        )
        try:
            self._enforce_trace_limits(evidence)
        except TraceNotAvailableError as exc:
            logger.warning(
                "Discarding oversized execution history while preserving net state "
                "for %s: %s",
                tx_hash,
                exc.reason,
            )
            evidence = replace(
                evidence,
                writes=[],
                sha3_operations=[],
                evm_step_count=0,
                degraded_reason="trace_limit",
            )
        journal = self.journal_builder.build(
            evidence.writes,
            evidence.prestate_diff,
            root_succeeded=receipt_identity.root_succeeded,
            evm_step_count=evidence.evm_step_count or None,
        )
        write_history_complete = evidence.evm_step_count > 0
        persistent_writes = [
            write
            for write in evidence.writes
            if write.get("namespace", "persistent") == "persistent"
        ]
        capabilities = {
            **asdict(journal.capabilities),
            "write_history_complete": write_history_complete,
            "address_attribution_complete": all(
                bool(write.get("address")) for write in evidence.writes
            ),
            "code_attribution_complete": (
                write_history_complete
                and all(
                    write.get("code_attribution") == "exact"
                    and bool(write.get("code_address"))
                    for write in persistent_writes
                )
            ),
            "degraded_reason": evidence.degraded_reason,
        }
        artifact = TransactionTraceArtifactData(
            chain_id=chain_id,
            tx_hash=tx_hash.lower(),
            block_hash=receipt_identity.block_hash,
            block_number=receipt_identity.block_number,
            transaction_index=receipt_identity.transaction_index,
            root_succeeded=receipt_identity.root_succeeded,
            transaction_from=self._optional_address(receipt.get("from")),
            transaction_to=self._optional_address(receipt.get("to")),
            created_contract=self._optional_address(receipt.get("contractAddress")),
            write_events=evidence.writes,
            prestate_diff=evidence.prestate_diff,
            preimage_lookup=self.preimage_resolver.build_preimage_lookup(
                evidence.sha3_operations
            ),
            capabilities=capabilities,
            trace_step_count=evidence.evm_step_count or None,
        )

        # A degraded trace returns an incomplete, useful net-state projection,
        # but is not cached so a later request can retry tracing.
        if self.trace_cache_repo and write_history_complete:
            try:
                await self.trace_cache_repo.save(artifact)
            except Exception as exc:
                logger.warning("Failed to save trace artifact: %s", exc)
        return artifact

    def _enforce_trace_limits(self, evidence: TransactionTraceEvidence) -> None:
        if len(evidence.writes) > self.settings.max_sstore_ops:
            raise TraceNotAvailableError("Trace exceeds the configured write limit")
        if evidence.evm_step_count > self.settings.max_trace_steps:
            raise TraceNotAvailableError("Trace exceeds the configured step limit")
        if len(evidence.sha3_operations) > self.settings.max_trace_sha3_ops:
            raise TraceNotAvailableError("Trace exceeds the configured SHA3 limit")

        preimage_bytes = 0
        for operation in evidence.sha3_operations:
            preimage = operation.get("preimage")
            if not isinstance(preimage, str):
                continue
            clean = preimage.removeprefix("0x")
            preimage_bytes += (len(clean) + 1) // 2
            if preimage_bytes > self.settings.max_trace_preimage_bytes:
                raise TraceNotAvailableError(
                    "Trace exceeds the configured preimage limit"
                )

    def build_journal(self, artifact: TransactionTraceArtifactData) -> StorageJournal:
        return self.journal_builder.build(
            artifact.write_events,
            artifact.prestate_diff,
            root_succeeded=artifact.root_succeeded,
            evm_step_count=artifact.trace_step_count,
        )

    def persistent_storage_owners(
        self,
        artifact: TransactionTraceArtifactData,
        journal: StorageJournal | None = None,
    ) -> tuple[str, ...]:
        """Enumerate storage owners from writes, including rolled-back/no-op writes."""
        journal = journal or self.build_journal(artifact)
        first_step: dict[str, int] = {}
        for event in journal.events:
            if event.namespace != StorageNamespace.PERSISTENT:
                continue
            first_step.setdefault(event.address, event.step)

        if not first_step and not artifact.capabilities.get(
            "write_history_complete", False
        ):
            # Degraded fallback: net-diff owners are useful but explicitly do
            # not prove complete execution-time write history.
            for state_side in ("pre", "post"):
                for address, state in artifact.prestate_diff.get(state_side, {}).items():
                    if state.get("storage"):
                        first_step.setdefault(address.lower(), 2**63 - 1)

        return tuple(sorted(first_step, key=lambda address: (first_step[address], address)))

    def project_trace_artifact(
        self,
        artifact: TransactionTraceArtifactData,
        contract_address: str,
        *,
        layout: Optional[StorageLayout] = None,
        sources: Optional[dict[str, str]] = None,
        layouts_by_code_address: Optional[dict[str, StorageLayout]] = None,
        sources_by_code_address: Optional[dict[str, dict[str, str]]] = None,
        journal: StorageJournal | None = None,
        preimages: PreimageIndex | None = None,
    ) -> TransactionDiff:
        """Decode one storage-owner projection without issuing another trace."""
        contract_address = Web3.to_checksum_address(contract_address)
        journal = journal or self.build_journal(artifact)
        code_attribution_complete = artifact.capabilities.get(
            "code_attribution_complete",
            False,
        )
        if not code_attribution_complete:
            # A raw struct-log target does not prove the effective EIP-7702
            # code source. Keep the writes, but do not apply a guessed layout.
            layout = None
            sources = None
            layouts_by_code_address = None
            sources_by_code_address = None
        raw_changes: list[RawChange] = []
        code_address_by_step: dict[int, str | None] = {}
        had_unknown_evidence = any(
            not write.get("address") for write in artifact.write_events
        )

        for history in journal.for_contract(
            contract_address,
            StorageNamespace.PERSISTENT,
        ):
            for event in history.writes:
                had_unknown_evidence |= event.value_before is None
                raw_changes.append(
                    (
                        event.slot,
                        event.value_before,
                        event.value_after,
                        event.pc,
                        event.step,
                    )
                )
                code_address_by_step[event.step] = (
                    event.code_address.lower() if event.code_address else None
                )

        write_history_complete = artifact.capabilities.get(
            "write_history_complete", bool(artifact.trace_step_count)
        )
        if not write_history_complete:
            raw_changes = [
                (self._normalize_slot(slot), old, new, None, index)
                for index, (slot, old, new) in enumerate(
                    self._extract_contract_changes(
                        artifact.prestate_diff,
                        contract_address,
                    )
                )
            ]

        raw_changes.sort(key=lambda change: change[4])
        storage_timelines = self._storage_value_timelines(
            artifact,
            journal,
            contract_address,
        )
        is_complete = (
            write_history_complete
            and code_attribution_complete
            and len(raw_changes) <= self.settings.max_sstore_ops
            and not had_unknown_evidence
        )
        if len(raw_changes) > self.settings.max_sstore_ops:
            raw_changes = raw_changes[: self.settings.max_sstore_ops]

        preimages = preimages or PreimageIndex.from_hex(artifact.preimage_lookup)
        layouts_by_code_address = {
            address.lower(): code_layout
            for address, code_layout in (layouts_by_code_address or {}).items()
        }
        sources_by_code_address = {
            address.lower(): code_sources
            for address, code_sources in (sources_by_code_address or {}).items()
        }
        grouped_changes: dict[str | None, list[RawChange]] = {}
        for raw_change in raw_changes:
            code_address = (
                code_address_by_step.get(raw_change[4])
                if layouts_by_code_address and write_history_complete
                else None
            )
            grouped_changes.setdefault(code_address, []).append(raw_change)
        decoded_changes = [
            change
            for code_address, code_changes in grouped_changes.items()
            for change in self._decode_changes(
                code_changes,
                layouts_by_code_address.get(code_address or "") or layout,
                preimages,
                storage_timelines,
                sources_by_code_address.get(code_address or "") or sources,
            )
        ]
        decoded_changes.sort(key=lambda change: change.change_index)
        self._apply_journal_metadata(decoded_changes, journal, contract_address)
        return TransactionDiff(
            chain_id=artifact.chain_id,
            contract_address=contract_address,
            tx_hash=artifact.tx_hash,
            block_number=artifact.block_number,
            changes=decoded_changes,
            is_complete=is_complete,
            layout=layout,
            trace_unavailable=False,
            execution_order_available=journal.capabilities.execution_order,
            frame_outcomes_available=journal.capabilities.frame_outcomes,
            write_old_values_available=journal.capabilities.write_old_values,
            final_state_values_available=journal.capabilities.final_state_values,
            trace_step_count=artifact.trace_step_count,
        )

    @staticmethod
    def _quantity(value: int | str) -> int:
        return int(value, 16) if isinstance(value, str) else int(value)

    @staticmethod
    def _optional_address(value) -> str | None:
        return str(value).lower() if value else None

    def _apply_journal_metadata(
        self,
        changes: list[StorageChange],
        journal: StorageJournal,
        contract_address: str,
    ) -> None:
        histories = journal.for_contract(
            contract_address,
            StorageNamespace.PERSISTENT,
        )
        history_by_slot = {history.slot: history for history in histories}
        events_by_key = {
            (event.slot, event.step): event
            for history in histories
            for event in history.writes
        }

        for change in changes:
            history = history_by_slot.get(change.slot)
            event = events_by_key.get((change.slot, change.change_index))
            if history:
                change.state_initial_value = history.initial_value
                change.state_final_value = history.final_value
                change.state_values_known = history.state_values_known
            if event:
                change.effect = event.effect.value
                change.frame_id = event.frame_id
                change.depth = event.depth
                change.code_address = event.code_address
                change.changed_value = event.changed_value
                change.frame_outcome = event.frame_outcome
                change.opcode = event.opcode
                change.namespace = event.namespace.value

    def _extract_contract_changes(
        self, trace_result: dict, contract_address: str
    ) -> list[tuple[str, str, str]]:
        """Extract storage changes for a specific contract from trace."""
        contract_address_lower = contract_address.lower()
        changes = []

        pre_state = trace_result.get("pre", {})
        post_state = trace_result.get("post", {})

        pre_storage = {}
        post_storage = {}

        for addr, state in pre_state.items():
            if addr.lower() == contract_address_lower:
                pre_storage = state.get("storage", {})
                break

        for addr, state in post_state.items():
            if addr.lower() == contract_address_lower:
                post_storage = state.get("storage", {})
                break

        all_slots = set(pre_storage.keys()) | set(post_storage.keys())
        zero_value = "0x" + "0" * 64

        # Sorted so a degraded trace lists its slots the same way every time.
        for slot in sorted(all_slots, key=self._normalize_slot):
            normalized_slot = self._normalize_slot(slot)
            old_val = pre_storage.get(slot, zero_value)
            new_val = post_storage.get(slot, zero_value)

            old_val = self._normalize_value(old_val)
            new_val = self._normalize_value(new_val)

            if old_val != new_val:
                changes.append((normalized_slot, old_val, new_val))

        return changes

    def _normalize_slot(self, slot: str) -> str:
        """Normalize a slot to 0x-prefixed, 64-char hex."""
        if isinstance(slot, int):
            return f"0x{slot:064x}"
        if not slot.startswith("0x"):
            slot = "0x" + slot
        hex_part = slot[2:]
        padded = hex_part.zfill(64)
        return "0x" + padded.lower()

    def _normalize_value(self, value: str) -> str:
        """Normalize a storage value to full 32-byte hex."""
        if isinstance(value, int):
            return f"0x{value:064x}"
        if not value.startswith("0x"):
            value = "0x" + value
        hex_part = value[2:]
        padded = hex_part.zfill(64)
        return "0x" + padded.lower()

    def _storage_value_timelines(
        self,
        artifact: TransactionTraceArtifactData,
        journal: StorageJournal,
        contract_address: str,
    ) -> dict[int, SlotTimeline]:
        """Return proven initial words plus durable writes for one owner."""
        normalized_address = contract_address.lower()
        initial_by_slot: dict[int, int] = {}
        for raw_address, state in artifact.prestate_diff.get("pre", {}).items():
            if raw_address.lower() != normalized_address:
                continue
            initial_by_slot.update(
                {
                    int(self._normalize_slot(slot), 16): int(
                        self._normalize_value(value),
                        16,
                    )
                    for slot, value in state.get("storage", {}).items()
                }
            )

        writes_by_slot: dict[int, list[tuple[int, int]]] = {}
        for history in journal.for_contract(
            contract_address,
            StorageNamespace.PERSISTENT,
        ):
            slot = int(history.slot, 16)
            if history.initial_value is not None:
                initial_by_slot.setdefault(slot, int(history.initial_value, 16))
            for event in history.writes:
                if event.effect == WriteEffect.REVERTED:
                    continue
                writes_by_slot.setdefault(slot, []).append(
                    (event.step, int(event.value_after, 16))
                )

        return {
            slot: (
                initial_by_slot.get(slot),
                tuple(sorted(writes_by_slot.get(slot, ()))),
            )
            for slot in initial_by_slot.keys() | writes_by_slot.keys()
        }

    @staticmethod
    def _vyper_layout_evidence_conflicts(
        resolver: SlotResolver,
        raw_changes: list[RawChange],
        preimages: PreimageIndex,
    ) -> list[int]:
        """Find observed Vyper mapping bases that contradict an inferred layout."""
        layout = resolver.layout
        if layout.language != "Vyper" or not any(
            variable.provenance == "source_inference"
            for variable in layout.variables
        ):
            return []

        conflicts: set[int] = set()
        for slot, *_ in raw_changes:
            preimage = preimages.get(int(slot, 16))
            if preimage is None or len(preimage) != 64:
                continue
            base_slot = int.from_bytes(preimage[:32], "big")
            if base_slot < resolver.declared_end and not resolver.is_mapping(base_slot):
                conflicts.add(base_slot)
        return sorted(conflicts)

    def _decode_changes(
        self,
        raw_changes: list[RawChange],
        layout: StorageLayout | None,
        preimages: PreimageIndex | dict[str, str] | None = None,
        storage_timelines: dict[int, SlotTimeline] | None = None,
        sources: dict[str, str] | None = None,
    ) -> list[StorageChange]:
        """Attach the proven layout meaning and decoded values to each write."""
        if not isinstance(preimages, PreimageIndex):
            preimages = PreimageIndex.from_hex(preimages)

        resolver = None
        if layout:
            resolver = SlotResolver(
                layout,
                preimages,
                constant_preimages=(
                    partial(
                        self.preimage_resolver.build_constant_preimage_lookup,
                        sources,
                        layout,
                    )
                    if sources
                    else None
                ),
            )
            conflicts = self._vyper_layout_evidence_conflicts(
                resolver, raw_changes, preimages
            )
            if conflicts:
                logger.warning(
                    "Rejecting inferred Vyper layout %s: observed mapping base slots %s "
                    "contradict the inferred layout",
                    layout.contract_name,
                    conflicts,
                )
                resolver = None

        values = StepValues(storage_timelines)
        words: list[StorageWord | None] = []
        unproven: set[str] = set()
        for slot, old_value, new_value, _, step in raw_changes:
            word = resolver.resolve(int(slot, 16)) if resolver else None
            if word:
                word = prove_word(
                    word,
                    old_value=old_value,
                    new_value=new_value,
                    step=step,
                    values=values,
                )
            if word is None:
                unproven.add(slot)
            words.append(word)

        changes = []
        for (slot, old_value, new_value, pc, step), word in zip(raw_changes, words):
            if slot in unproven:
                # One unproven write leaves the whole slot raw, so its history
                # never mixes a named value with an unexplained one.
                word = None
            old_decoded, new_decoded = self.decoder.decode_write(
                word, old_value, new_value
            )
            changes.append(
                StorageChange(
                    slot=slot,
                    old_value=old_value,
                    new_value=new_value,
                    word=word,
                    old_decoded=old_decoded,
                    new_decoded=new_decoded,
                    change_index=step,
                    pc=pc,
                )
            )
        logger.debug(
            "Resolved %s of %s storage writes",
            sum(change.word is not None for change in changes),
            len(changes),
        )
        return changes
