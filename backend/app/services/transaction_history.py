"""Transaction-wide storage-owner resolution and projection."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass

from app.config import Settings
from app.db import async_session_factory
from app.models.domain import ContractMetadata, StorageLayout, TransactionDiff
from app.models.errors import NotAContractError
from app.repositories.compiler_artifacts import CompilerArtifactRepository
from app.repositories.contracts import ContractRepository
from app.repositories.source_cache import SourceCacheRepository
from app.repositories.trace_cache import TransactionTraceArtifactData
from app.services.layout import LayoutParser
from app.services.resolver import ContractResolver
from app.services.tracer import TransactionAnalysisService
from app.services.tracer.journal import StorageJournal
from app.services.tracer.preimage_index import PreimageIndex
from app.services.verification import VerificationService
from app.services.web3_provider import SharedCodeReader, Web3Provider


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ContractHistoryProjection:
    storage_address: str
    metadata: ContractMetadata | None
    diff: TransactionDiff
    code_addresses: tuple[str, ...]
    display_name: str | None
    layouts_by_code_address: dict[str, StorageLayout]
    resolution_status: str
    errors: tuple[str, ...]


@dataclass(frozen=True)
class TransactionHistoryAnalysis:
    artifact: TransactionTraceArtifactData
    journal: StorageJournal
    contracts: tuple[ContractHistoryProjection, ...]


@dataclass(frozen=True)
class MetadataResolution:
    metadata: ContractMetadata | None
    status: str
    error: str | None = None


class TransactionHistoryService:
    """Resolve and decode every persistent storage owner from one trace."""

    def __init__(
        self,
        tracer: TransactionAnalysisService,
        web3_provider: Web3Provider,
        settings: Settings,
        layout_parser: LayoutParser,
        verification_service: VerificationService,
    ):
        self.tracer = tracer
        self.web3_provider = web3_provider
        self.settings = settings
        self.layout_parser = layout_parser
        self.verification_service = verification_service

    async def analyze(
        self,
        chain_id: int,
        tx_hash: str,
        *,
        storage_addresses: tuple[str, ...] | None = None,
        receipt: dict | None = None,
    ) -> TransactionHistoryAnalysis:
        artifact = await self.tracer.load_trace_artifact(
            chain_id,
            tx_hash,
            receipt,
        )
        journal = self.tracer.build_journal(artifact)
        preimages = PreimageIndex.from_hex(artifact.preimage_lookup)
        discovered_owners = storage_addresses or self.tracer.persistent_storage_owners(
            artifact,
            journal,
        )
        owners = tuple(dict.fromkeys(owner.lower() for owner in discovered_owners))
        code_addresses_by_owner: dict[str, tuple[str, ...]] = {}
        if artifact.capabilities.get("code_attribution_complete", False):
            for event in journal.events:
                if event.namespace.value != "persistent" or not event.code_address:
                    continue
                owner = event.address.lower()
                code_address = event.code_address.lower()
                current = list(code_addresses_by_owner.get(owner, ()))
                if code_address not in current:
                    current.append(code_address)
                    code_addresses_by_owner[owner] = tuple(current)

        direct_targets = {
            code_address
            for owner in owners
            for code_address in code_addresses_by_owner.get(owner, ())
        }

        semaphore = asyncio.Semaphore(
            max(1, self.settings.max_parallel_contract_resolutions)
        )
        retry_semaphore = asyncio.Semaphore(
            max(1, self.settings.contract_resolution_retry_concurrency)
        )
        code_reader = SharedCodeReader(self.web3_provider)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.settings.transaction_resolution_budget_seconds

        async def resolve_target(
            target: str,
            *,
            follow_proxy: bool,
            follow_delegation: bool = True,
        ) -> MetadataResolution:
            last_error: Exception | None = None
            for attempt in range(2):
                remaining = deadline - loop.time()
                if remaining <= 0:
                    last_error = TimeoutError("transaction resolution budget exhausted")
                    break
                if attempt:
                    await asyncio.sleep(min(
                        self.settings.contract_resolution_retry_delay_seconds,
                        max(0, remaining),
                    ))
                limiter = semaphore if attempt == 0 else retry_semaphore
                try:
                    async with limiter:
                        remaining = deadline - loop.time()
                        if remaining <= 0:
                            raise TimeoutError(
                                "transaction resolution budget exhausted"
                            )
                        timeout = min(
                            self.settings.contract_resolution_timeout_seconds,
                            remaining,
                        )
                        metadata = await asyncio.wait_for(
                            self._resolve_metadata(
                                chain_id,
                                target,
                                artifact.block_number,
                                code_reader,
                                follow_proxy=follow_proxy,
                                follow_delegation=follow_delegation,
                            ),
                            timeout=timeout,
                        )
                    return MetadataResolution(
                        metadata=metadata,
                        status=(
                            "resolved"
                            if (
                                metadata.is_verified
                                or (
                                    (resolved_layout := self._layout(metadata))
                                    and resolved_layout.variables
                                )
                            )
                            else "no_verified_source"
                        ),
                    )
                except Exception as exc:
                    last_error = exc
                    if isinstance(exc, NotAContractError):
                        break

            assert last_error is not None
            timed_out = isinstance(last_error, (asyncio.TimeoutError, TimeoutError))
            status = "timed_out" if timed_out else "failed"
            return MetadataResolution(
                metadata=None,
                status=status,
                error=(
                    f"{target.lower()}: {type(last_error).__name__}: "
                    "historical resolution failed"
                ),
            )

        async def resolve_targets(
            targets: tuple[str, ...] | list[str],
            *,
            follow_proxy: bool,
            follow_delegation: bool = True,
        ) -> dict[str, MetadataResolution]:
            """Resolve lazily so a large transaction cannot schedule unbounded work."""
            ordered = tuple(dict.fromkeys(targets))
            resolved: dict[str, MetadataResolution] = {}
            pending = iter(ordered)

            async def worker() -> None:
                for target in pending:
                    if loop.time() >= deadline:
                        return
                    resolved[target] = await resolve_target(
                        target,
                        follow_proxy=follow_proxy,
                        follow_delegation=follow_delegation,
                    )

            await asyncio.gather(*(
                worker()
                for _ in range(min(
                    len(ordered),
                    max(1, self.settings.max_parallel_contract_resolutions),
                ))
            ))

            for target in ordered:
                resolved.setdefault(
                    target,
                    MetadataResolution(
                        metadata=None,
                        status="not_resolved",
                    ),
                )
            return resolved

        owner_resolutions = await resolve_targets(
            owners,
            follow_proxy=True,
        )

        direct_resolutions: dict[str, MetadataResolution] = {}
        pending_direct_targets: list[str] = []
        for owner in owners:
            owner_result = owner_resolutions[owner]
            for target in code_addresses_by_owner.get(owner.lower(), ()):
                # Do not repeat an exhausted self-address lookup. A successfully
                # identified proxy still needs a direct pass for its own code.
                if (
                    target == owner.lower()
                    and (
                        owner_result.metadata is None
                        or not owner_result.metadata.is_proxy
                    )
                ):
                    direct_resolutions[target] = owner_result
                elif target not in pending_direct_targets:
                    pending_direct_targets.append(target)

        if pending_direct_targets:
            direct_resolutions.update(
                await resolve_targets(
                    pending_direct_targets,
                    follow_proxy=False,
                    follow_delegation=False,
                )
            )

        async def project(address: str) -> ContractHistoryProjection:
            owner_resolution = owner_resolutions[address]
            metadata = owner_resolution.metadata
            code_addresses = code_addresses_by_owner.get(address.lower(), ())
            direct_metadata = {
                target: resolution.metadata
                for target in code_addresses
                if (
                    (resolution := direct_resolutions.get(target)) is not None
                    and resolution.metadata is not None
                )
            }

            owner_layout = self._layout(metadata)
            layouts_by_code_address: dict[str, StorageLayout] = {}
            sources_by_code_address: dict[str, dict[str, str]] = {}
            for target, resolved in direct_metadata.items():
                direct_layout = self._layout(resolved)
                if direct_layout is not None and direct_layout.variables:
                    layouts_by_code_address[target] = direct_layout
                    if resolved.sources:
                        sources_by_code_address[target] = resolved.sources
                    continue

                # External Solidity libraries execute with DELEGATECALL and
                # receive caller-owned storage pointers. Their own compiler
                # layout is correctly empty; the storage owner's exact layout
                # is the only layout which can name those writes.
                if (
                    owner_layout is not None
                    and owner_layout.variables
                    and self._is_verified_solidity_library(resolved)
                ):
                    layouts_by_code_address[target] = owner_layout
                    if metadata and metadata.sources:
                        sources_by_code_address[target] = metadata.sources

            diff = self.tracer.project_trace_artifact(
                artifact,
                address,
                layouts_by_code_address=layouts_by_code_address,
                sources_by_code_address=sources_by_code_address,
                journal=journal,
                preimages=preimages,
            )
            code_layout_names = [
                layouts_by_code_address[target].contract_name
                for target in code_addresses
                if target in layouts_by_code_address
            ]
            matching_proxy_name = (
                metadata.name
                if metadata
                and metadata.name
                and any(
                    self._names_match(metadata.name, layout_name)
                    for layout_name in code_layout_names
                )
                else None
            )
            display_names = [
                (
                    direct_metadata[address.lower()].name
                    if address.lower() in direct_metadata
                    and not (metadata and metadata.is_proxy)
                    else None
                ),
                matching_proxy_name,
                *code_layout_names,
                *(
                    direct_metadata[target].name
                    if target in direct_metadata
                    else None
                    for target in code_addresses
                ),
                metadata.name if metadata else None,
            ]
            display_name = self._preferred_name(display_names)
            relevant_resolutions = [
                owner_resolution,
                *(
                    direct_resolutions[target]
                    for target in code_addresses
                    if target in direct_resolutions
                    and direct_resolutions[target] is not owner_resolution
                ),
            ]
            errors = tuple(dict.fromkeys(
                resolution.error
                for resolution in relevant_resolutions
                if resolution.error
            ))
            statuses = {resolution.status for resolution in relevant_resolutions}
            if "timed_out" in statuses:
                resolution_status = "timed_out"
            elif "failed" in statuses:
                resolution_status = "failed"
            elif "not_resolved" in statuses:
                resolution_status = "not_resolved"
            elif "resolved" in statuses:
                resolution_status = "resolved"
            else:
                resolution_status = "no_verified_source"
            return ContractHistoryProjection(
                storage_address=address.lower(),
                metadata=metadata,
                diff=diff,
                code_addresses=code_addresses,
                display_name=display_name,
                layouts_by_code_address=layouts_by_code_address,
                resolution_status=resolution_status,
                errors=errors,
            )

        projections = await asyncio.gather(*(project(owner) for owner in owners))
        logger.info(
            "Resolved %s storage owners with %s additional unique code addresses",
            len(owner_resolutions),
            len(direct_targets),
        )
        first_steps = {
            event.address: event.step
            for event in reversed(journal.events)
            if event.namespace.value == "persistent"
        }
        projections.sort(
            key=lambda item: (
                first_steps.get(item.storage_address, 2**63 - 1),
                item.storage_address,
            )
        )
        return TransactionHistoryAnalysis(
            artifact=artifact,
            journal=journal,
            contracts=tuple(projections),
        )

    async def _resolve_metadata(
        self,
        chain_id: int,
        address: str,
        block_number: int,
        code_reader: SharedCodeReader,
        *,
        follow_proxy: bool = True,
        follow_delegation: bool = True,
    ) -> ContractMetadata:
        # Each concurrent owner receives its own AsyncSession. SQLAlchemy does
        # not permit concurrent operations on one request-scoped session.
        async with async_session_factory() as session:
            resolver = ContractResolver(
                web3_provider=code_reader,
                settings=self.settings,
                verification_service=self.verification_service,
                source_cache_repo=SourceCacheRepository(session),
                contract_repo=ContractRepository(session),
                layout_parser=self.layout_parser,
                compiler_artifact_repo=CompilerArtifactRepository(session),
            )
            return await resolver.resolve(
                chain_id,
                address,
                block_number=block_number,
                follow_proxy=follow_proxy,
                follow_delegation=follow_delegation,
            )

    @staticmethod
    def _preferred_name(candidates: list[str | None]) -> str | None:
        generic = {
            "proxy",
            "appproxyupgradeable",
            "erc1967proxy",
            "fiattokenproxy",
            "ossifiableproxy",
            "vyper_contract",
        }
        return next(
            (name for name in candidates if name and name.lower() not in generic),
            next((name for name in candidates if name), None),
        )

    @staticmethod
    def _names_match(left: str, right: str) -> bool:
        def normalize(value: str) -> str:
            return "".join(
                character.lower() for character in value if character.isalnum()
            )

        return normalize(left) == normalize(right)

    @staticmethod
    def _is_verified_solidity_library(
        metadata: ContractMetadata | None,
    ) -> bool:
        if not (
            metadata
            and metadata.is_verified
            and metadata.name
            and metadata.sources
        ):
            return False
        declaration = re.compile(
            rf"\blibrary\s+{re.escape(metadata.name)}\b"
        )
        return any(
            declaration.search(source) is not None
            for source in metadata.sources.values()
        )

    @staticmethod
    def _layout(metadata: ContractMetadata | None) -> StorageLayout | None:
        if not metadata or not metadata.storage_layout:
            return None
        if isinstance(metadata.storage_layout, StorageLayout):
            return metadata.storage_layout
        try:
            return StorageLayout.from_dict(metadata.storage_layout)
        except Exception:
            return None
