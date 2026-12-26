"""Contract resolver for fetching metadata, proxy detection, and verification lookup."""

import asyncio
from functools import lru_cache
import logging
import re
from typing import Optional

from web3 import Web3

from app.config import Settings
from app.models.database import ContractSourceCache
from app.models.domain import (
    ContractMetadata,
    ProxyInfo,
    RawCompilerArtifact,
    StorageLayout,
    VerificationResult,
)
from app.models.errors import (
    CompilationPendingError,
    ExecutionFailedError,
    NotAContractError,
    RPCError,
)
from app.repositories.compiler_artifacts import CompilerArtifactRepository
from app.repositories.source_cache import SourceCacheRepository
from app.services.layout import LayoutParser
from app.services.namespace_storage import NamespaceStorageParser
from app.services.resolved_code import (
    EquivalentLayout,
    ResolvedCode,
    ResolvedCodeCache,
    code_identity,
)
from app.services.verification import VerificationService
from app.services.web3_provider import Web3Provider
from app.utils.vyper import vyper_storage_policy

logger = logging.getLogger(__name__)

# EIP-1967 Implementation Slot
EIP1967_IMPL_SLOT = (
    0x360894A13BA1A3210667C828492DB98DCA3E2076CC3735A920A3CA505D382BBC
)

# EIP-1822 UUPS Slot
EIP1822_SLOT = (
    0xC5F16F0FCC639FA48A6947836D9850F504798523BF8C9A3A87D5876CF622BCF7
)

# ZeppelinOS (pre-EIP-1967) Implementation Slot - keccak256("org.zeppelinos.proxy.implementation")
# Used by USDC and other older OpenZeppelin proxies
ZEPPELINOS_IMPL_SLOT = (
    0x7050C9E0F4CA769C69BD3A8EF740BC37934F8E2C036E5A723FD8EE048ED3F8C3
)

# EIP-1967 Beacon Slot - keccak256("eip1967.proxy.beacon") - 1
# Used by Euler EVK, OpenZeppelin BeaconProxy, and other upgradeable contracts
EIP1967_BEACON_SLOT = (
    0xA3F0AD74E5423AEFD80D3EF4346578335A9A72AEAEE59FF6CB3582B35133D50
)

# Standard beacon implementation() function selector
BEACON_IMPL_SELECTOR = "0x5c60da1b"

# ERC-897 proxyType() function selector
ERC897_PROXY_TYPE_SELECTOR = "0x4555d5c9"

# Gnosis Safe proxy masterCopy() function selector
GNOSIS_SAFE_MASTER_COPY_SELECTOR = "0xa619486e"

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"

# EIP-7702 delegation designator: 0xef0100 || 20-byte delegate address.
EIP7702_PREFIX = bytes.fromhex("ef0100")

# EIP-1167 Minimal Proxy bytecode patterns
# Standard: 363d3d373d3d3d363d73<address>5af43d82803e903d91602b57fd5bf3
EIP1167_PREFIX = bytes.fromhex("363d3d373d3d3d363d73")
EIP1167_SUFFIX = bytes.fromhex("5af43d82803e903d91602b57fd5bf3")

# Vyper minimal proxy variant
VYPER_PROXY_PREFIX = bytes.fromhex("366000600037611000600036600073")
VYPER_PROXY_SUFFIX = bytes.fromhex("5af4602c57600080fd5b6110006000f3")

# Each twin may need a compile, so a widely copied contract is left alone.
MAX_EQUIVALENT_TWINS = 25


def _parse_eip7702_designator(bytecode: bytes) -> Optional[str]:
    """Return the one-hop delegate from an exact EIP-7702 designator."""
    if len(bytecode) != 23 or not bytecode.startswith(EIP7702_PREFIX):
        return None
    return Web3.to_checksum_address(bytecode[3:])


class ContractResolver:
    """Resolves contract metadata from address."""

    def __init__(
        self,
        web3_provider: Web3Provider,
        settings: Settings,
        verification_service: VerificationService,
        source_cache_repo: SourceCacheRepository,
        layout_parser: Optional[LayoutParser] = None,
        compiler_artifact_repo: Optional[CompilerArtifactRepository] = None,
        code_cache: Optional[ResolvedCodeCache] = None,
        compile_wait_seconds: float | None = None,
    ):
        self.web3_provider = web3_provider
        self.settings = settings
        self.verification_service = verification_service
        self.source_cache_repo = source_cache_repo
        self.layout_parser = layout_parser or LayoutParser()
        self.namespace_parser = NamespaceStorageParser()
        self.compiler_artifact_repo = compiler_artifact_repo
        self.code_cache = code_cache or ResolvedCodeCache(
            settings.resolved_code_cache_bytes
        )
        # None waits for a compile to end instead of inferring from source.
        self.compile_wait_seconds = compile_wait_seconds

    async def resolve(
        self,
        chain_id: int,
        address: str,
        block_number: int,
        follow_proxy: bool = True,
        follow_delegation: bool = True,
    ) -> ContractMetadata:
        """
        Resolve full contract metadata.

        Code, delegation, and proxy state are read from the chain every time.
        Only what follows from the code itself comes from the cache.
        """
        address = Web3.to_checksum_address(address)

        bytecode = await self._check_is_contract(chain_id, address, block_number)
        code_hash = Web3.keccak(bytecode).hex()
        delegate_address = _parse_eip7702_designator(bytecode)
        if delegate_address and follow_delegation:
            return await self._resolve_delegated(
                chain_id=chain_id,
                authority_address=address,
                designator_hash=code_hash,
                delegate_address=delegate_address,
                block_number=block_number,
            )
        if delegate_address:
            # The protocol follows a delegation exactly once. Callers that
            # already followed one hop must treat these bytes as loaded code.
            return ContractMetadata(
                chain_id=chain_id,
                address=address,
                code_hash=code_hash,
                delegation_status="nested",
            )

        proxy_info = (
            await self.detect_proxy(chain_id, address, block_number, bytecode)
            if follow_proxy
            else None
        )

        # Source data belongs to the code that runs, not to the address whose
        # storage is being interpreted.
        code_address = address
        code = bytecode
        if proxy_info:
            code_address = Web3.to_checksum_address(
                proxy_info.implementation_address
            )
            code = await self._read_code(chain_id, code_address, block_number)
        resolved = (
            await self._resolve_code(
                chain_id,
                code_address,
                Web3.keccak(code).hex() if proxy_info else code_hash,
                code,
            )
            if code
            else ResolvedCode()
        )
        verification = resolved.verification
        return ContractMetadata(
            chain_id=chain_id,
            address=address,
            code_hash=code_hash,
            is_proxy=proxy_info is not None,
            proxy_type=proxy_info.proxy_type if proxy_info else None,
            implementation_address=code_address if proxy_info else None,
            is_verified=resolved.is_verified,
            verification_source=(
                verification.source if resolved.is_verified else None
            ),
            name=verification.name if verification else None,
            compiler_version=(
                verification.compiler_version if verification else None
            ),
            compilation_target=(
                verification.compilation_target if verification else None
            ),
            sources=verification.sources if verification else None,
            compiler_settings=(
                verification.compiler_settings if verification else None
            ),
            storage_layout=resolved.layout,
            compiler_artifact_fingerprint=resolved.compiler_artifact_fingerprint,
            layout_provenance=resolved.layout_provenance,
            layout_source_address=resolved.layout_source_address,
            layout_pending=resolved.is_pending,
        )

    async def _resolve_code(
        self,
        chain_id: int,
        code_address: str,
        code_hash: str,
        bytecode: bytes,
    ) -> ResolvedCode:
        """Resolve source and layout once for each exact piece of code."""
        identity = code_identity(chain_id, code_address, code_hash)
        cached = self.code_cache.get(identity)
        if cached is not None:
            return cached
        # Someone who waits for a whole compile must not hold up those who don't.
        waits_for_compile = self.compile_wait_seconds is None
        async with self.code_cache.hold((identity, waits_for_compile)):
            cached = self.code_cache.get(identity)
            if cached is not None:
                return cached
            verification = await self.verification_service.resolve(
                chain_id,
                code_address,
                code_hash,
                self.source_cache_repo,
            )
            if verification is None:
                # Someone may verify it at any time, so this is asked again.
                return await self._resolve_equivalent_code(
                    chain_id,
                    code_hash,
                    bytecode,
                )
            resolved = await self._resolve_verified_code(code_address, verification)
            if resolved.is_final:
                self.code_cache.put(identity, resolved)
            return resolved

    async def _resolve_verified_code(
        self,
        code_address: str,
        verification: VerificationResult,
    ) -> ResolvedCode:
        """Find the most exact layout the verified source supports."""
        parsed_layout = None
        compiler_artifact = None
        namespace_compiler_output = None
        exact_namespace_base = False
        is_final = True
        is_pending = False
        language = verification.language or "Solidity"

        if verification.storage_layout:
            try:
                if "types" in verification.storage_layout and "storage" in verification.storage_layout:
                    parsed_layout = self.layout_parser.parse_from_raw_layout(
                        contract_name=verification.name or "",
                        raw_layout=verification.storage_layout,
                    )
                else:
                    parsed_layout = StorageLayout.from_dict(verification.storage_layout)
                if parsed_layout and language == "Vyper":
                    parsed_layout.compiler_version = verification.compiler_version
                    parsed_layout.storage_scheme = vyper_storage_policy(
                        verification.compiler_version
                    ).storage_scheme
                if parsed_layout and verification.sources and verification.compiler_version:
                    standard_input = {
                        "language": language,
                        "sources": {
                            filename: {"content": content}
                            for filename, content in verification.sources.items()
                        },
                        "settings": verification.compiler_settings or {},
                    }
                    compiler_artifact = self.layout_parser._make_artifact(
                        language=language,
                        compiler_version=verification.compiler_version,
                        pipeline="verified-layout",
                        standard_input=standard_input,
                        compiler_output={
                            "storageLayout": verification.storage_layout,
                        },
                        sources=verification.sources,
                    )
                    if self.compiler_artifact_repo:
                        await self.compiler_artifact_repo.save(compiler_artifact)
            except Exception as e:
                logger.warning(f"Failed to parse layout from verification: {e}")
                parsed_layout = None
                is_final = False

        has_erc7201_annotation = bool(
            verification.sources
            and language == "Solidity"
            and any(
                "@custom:storage-location erc7201:" in source
                for source in verification.sources.values()
            )
        )
        # Without a published layout, compile rather than infer from the source.
        if (
            verification.sources
            and verification.compiler_version
            and language == "Solidity"
            and (
                has_erc7201_annotation
                or (
                    parsed_layout is None
                    and self.layout_parser.solc_reports_layout(
                        verification.compiler_version
                    )
                )
            )
        ):
            compilation_target = None
            if (
                verification.compilation_target
                and len(verification.compilation_target) == 1
            ):
                target_path, target_name = next(
                    iter(verification.compilation_target.items())
                )
                compilation_target = f"{target_path}:{target_name}"
            try:
                parsed_layout, compiler_artifact = (
                    await self.layout_parser.parse_with_artifact(
                        contract_name=verification.name or "",
                        sources=verification.sources,
                        compiler_version=verification.compiler_version,
                        compiler_settings=verification.compiler_settings,
                        metadata_settings=verification.compiler_settings,
                        contract_fqname=compilation_target,
                        compiler_artifact_repo=self.compiler_artifact_repo,
                        compile_wait_seconds=self.compile_wait_seconds,
                    )
                )
                exact_namespace_base = True
                harness_source = (
                    self.namespace_parser.build_exact_erc7201_harness(
                        compiler_artifact.compiler_output
                    )
                )
                if harness_source:
                    namespace_types, namespace_compiler_output = (
                        await self.layout_parser.compile_exact_namespace_types(
                            sources=verification.sources,
                            compiler_version=verification.compiler_version,
                            compiler_settings=verification.compiler_settings,
                            harness_source=harness_source,
                            compiler_artifact_repo=self.compiler_artifact_repo,
                            compile_wait_seconds=self.compile_wait_seconds,
                        )
                    )
                    for type_id, type_info in namespace_types.items():
                        existing = parsed_layout.types.get(type_id)
                        if existing is not None and existing != type_info:
                            raise ValueError(
                                f"Conflicting compiler type definition for {type_id}"
                            )
                        parsed_layout.types[type_id] = type_info
            except Exception as e:
                is_final = False
                is_pending = isinstance(e, CompilationPendingError)
                logger.warning(
                    "Exact Solidity layout unavailable for %s: %s",
                    code_address,
                    e,
                )

        # Sourcify can return a deliberately empty compiler layout for old
        # compiler versions and contracts that exclusively use custom storage
        # pointers. Derive those layouts from verified source without compiling.
        if verification.sources and language != "Vyper":
            try:
                if parsed_layout is None:
                    parsed_layout = StorageLayout(
                        contract_name=verification.name or "",
                        variables=[],
                        types={},
                        language=language,
                    )
                if not parsed_layout.variables and not exact_namespace_base:
                    conventional_layout = self.namespace_parser.parse_standard_storage(
                        verification.sources,
                        verification.name or parsed_layout.contract_name,
                    )
                    if conventional_layout:
                        parsed_layout = self._merge_layouts(parsed_layout, conventional_layout)
                namespace_layout = self.namespace_parser.parse_namespaced_storage(
                    verification.sources
                )
                if namespace_layout and len(namespace_layout.variables) > 0:
                    logger.info(
                        f"Found namespaced storage with {len(namespace_layout.variables)} "
                        f"additional variables"
                    )
                    # Merge namespace variables with standard layout
                    parsed_layout = self._merge_layouts(parsed_layout, namespace_layout)
                unstructured_layout = self.namespace_parser.parse_unstructured_constants(
                    verification.sources
                )
                if unstructured_layout and len(unstructured_layout.variables) > 0:
                    parsed_layout = self._merge_layouts(parsed_layout, unstructured_layout)
            except Exception as e:
                logger.warning(f"Failed to parse verified source storage: {e}")

        if (
            verification.sources
            and language == "Vyper"
            and not (parsed_layout and parsed_layout.variables)
        ):
            policy = vyper_storage_policy(verification.compiler_version)
            inferred = None
            is_compiled = False
            # Vyper 0.4 spreads storage over modules, which the entry source
            # alone cannot place.
            if policy.version is None or policy.version < (0, 4, 0):
                try:
                    inferred = self.namespace_parser.parse_vyper_storage(
                        verification.sources,
                        verification.name or "",
                        verification.compiler_version,
                    )
                except Exception as e:
                    logger.warning(f"Failed to parse verified Vyper storage: {e}")
            if policy.compiler_layout_supported:
                compile_wait = self.compile_wait_seconds
                if inferred and compile_wait is not None:
                    # The slots are known; the compiler confirms them later.
                    compile_wait = 0
                try:
                    parsed_layout, compiler_artifact = (
                        await self.layout_parser.parse_vyper_with_artifact(
                            verification.name or "",
                            verification.sources,
                            verification.compiler_version or "",
                            entry_source=(
                                next(iter(verification.compilation_target))
                                if verification.compilation_target
                                and len(verification.compilation_target) == 1
                                else None
                            ),
                            compiler_settings=verification.compiler_settings,
                            compiler_artifact_repo=self.compiler_artifact_repo,
                            compile_wait_seconds=compile_wait,
                        )
                    )
                    is_compiled = True
                except CompilationPendingError:
                    is_final = False
                    is_pending = True
                except Exception as e:
                    is_final = False
                    logger.warning(
                        "Exact Vyper layout unavailable for %s: %s",
                        verification.compiler_version,
                        e,
                    )
            if inferred and not is_compiled:
                parsed_layout = inferred

        has_exact_compiler_layout = bool(
            compiler_artifact
            or (
                verification.storage_layout is not None
                and language != "Vyper"
            )
        )
        if parsed_layout and not parsed_layout.variables and not has_exact_compiler_layout:
            parsed_layout = None
        if parsed_layout:
            parsed_layout.language = language
            parsed_layout.compiler_version = verification.compiler_version
            if language == "Vyper" and not parsed_layout.storage_scheme:
                parsed_layout.storage_scheme = vyper_storage_policy(
                    verification.compiler_version
                ).storage_scheme
            elif language == "Solidity" and not parsed_layout.storage_scheme:
                parsed_layout.storage_scheme = "solidity"
            if (
                language == "Solidity"
                and compiler_artifact
                and verification.sources
            ):
                parsed_layout = self.namespace_parser.promote_exact_erc7201(
                    parsed_layout,
                    compiler_output=(
                        namespace_compiler_output
                        or compiler_artifact.compiler_output
                    ),
                    sources=verification.sources,
                    compiler_version=verification.compiler_version,
                    max_slots=self.settings.max_slots_per_contract,
                )
        return ResolvedCode(
            verification=verification,
            is_verified=True,
            layout=parsed_layout,
            compiler_artifact_fingerprint=(
                compiler_artifact.fingerprint if compiler_artifact else None
            ),
            layout_provenance="verified_source" if parsed_layout else None,
            layout_source_address=code_address if parsed_layout else None,
            is_final=is_final,
            is_pending=is_pending,
        )

    async def _resolve_delegated(
        self,
        *,
        chain_id: int,
        authority_address: str,
        designator_hash: str,
        delegate_address: str,
        block_number: int,
    ) -> ContractMetadata:
        """Compose delegate code metadata with authority storage identity."""
        try:
            delegate = await self.resolve(
                chain_id,
                delegate_address,
                block_number=block_number,
                follow_proxy=False,
                follow_delegation=False,
            )
        except NotAContractError:
            delegate = None

        return ContractMetadata(
            chain_id=chain_id,
            address=authority_address,
            code_hash=designator_hash,
            is_delegated=True,
            delegate_address=delegate_address,
            delegate_code_hash=delegate.code_hash if delegate else None,
            delegation_status=(
                delegate.delegation_status
                if delegate and delegate.delegation_status
                else "ok"
                if delegate
                else "empty"
            ),
            is_proxy=False,
            proxy_type=None,
            implementation_address=None,
            is_verified=delegate.is_verified if delegate else False,
            verification_source=(
                delegate.verification_source if delegate else None
            ),
            name=delegate.name if delegate else None,
            compiler_version=delegate.compiler_version if delegate else None,
            compilation_target=delegate.compilation_target if delegate else None,
            sources=delegate.sources if delegate else None,
            compiler_settings=delegate.compiler_settings if delegate else None,
            storage_layout=delegate.storage_layout if delegate else None,
            compiler_artifact_fingerprint=(
                delegate.compiler_artifact_fingerprint if delegate else None
            ),
            layout_provenance=delegate.layout_provenance if delegate else None,
            layout_source_address=(
                delegate.layout_source_address if delegate else None
            ),
            layout_pending=delegate.layout_pending if delegate else False,
        )

    async def _resolve_equivalent_code(
        self,
        chain_id: int,
        code_hash: str,
        runtime_bytecode: bytes,
    ) -> ResolvedCode:
        """Borrow a layout from verified twins, if they all prove the same one."""
        twins = await self.source_cache_repo.get_verified_twins(
            chain_id,
            code_hash,
            limit=MAX_EQUIVALENT_TWINS + 1,
        )
        if len(twins) > MAX_EQUIVALENT_TWINS:
            return ResolvedCode(is_final=False)

        is_pending = False
        proofs: dict[str, EquivalentLayout] = {}
        for address in twins:
            identity = code_identity(chain_id, address, code_hash)
            if self.code_cache.has_proof(identity):
                proof = self.code_cache.get_proof(identity)
            else:
                twin = await self.source_cache_repo.get(chain_id, address, code_hash)
                try:
                    proof = await self._prove_equivalent_twin(twin, runtime_bytecode)
                except Exception as exc:
                    is_pending |= isinstance(exc, CompilationPendingError)
                    logger.info(
                        "Equivalent layout proof unavailable for %s: %s",
                        address,
                        exc,
                    )
                    continue
                self.code_cache.put_proof(identity, proof)
            if proof is not None:
                proofs.setdefault(proof.layout_identity, proof)

        if len(proofs) > 1:
            logger.warning(
                "Rejecting ambiguous equivalent layouts for code hash %s",
                code_hash,
            )
        if len(proofs) != 1:
            return ResolvedCode(is_final=False, is_pending=is_pending)
        proof = next(iter(proofs.values()))
        return ResolvedCode(
            verification=proof.verification,
            is_verified=False,
            layout=proof.layout,
            compiler_artifact_fingerprint=proof.artifact_fingerprint,
            layout_provenance="bytecode_equivalent",
            layout_source_address=proof.source_address,
            is_final=False,
            is_pending=is_pending,
        )

    async def _prove_equivalent_twin(
        self,
        twin: ContractSourceCache | None,
        runtime_bytecode: bytes,
    ) -> EquivalentLayout | None:
        """Prove a twin by compiling it. An error means there is no answer yet."""
        if twin is None or not isinstance(twin.result, dict):
            return None
        verification = VerificationResult.from_dict(twin.result)
        if (
            verification.language not in {"Solidity", "Vyper"}
            or verification.match_type not in {"full", "exact_match"}
            or not verification.sources
            or not verification.compiler_version
        ):
            return None

        compilation_target = None
        entry_source = None
        if verification.compilation_target:
            if len(verification.compilation_target) != 1:
                return None
            target_path, target_name = next(
                iter(verification.compilation_target.items())
            )
            compilation_target = f"{target_path}:{target_name}"
            entry_source = target_path
        contract_name = verification.name
        if not contract_name:
            return None

        if verification.language == "Vyper":
            layout, artifact = (
                await self.layout_parser.parse_vyper_with_artifact(
                    contract_name=contract_name,
                    sources=verification.sources,
                    compiler_version=verification.compiler_version,
                    entry_source=entry_source,
                    compiler_settings=verification.compiler_settings,
                    compiler_artifact_repo=self.compiler_artifact_repo,
                    include_runtime=True,
                    compile_wait_seconds=self.compile_wait_seconds,
                )
            )
            if not self._vyper_artifact_matches_runtime(
                artifact,
                runtime_bytecode,
            ):
                return None
        else:
            layout, artifact = await self.layout_parser.parse_with_artifact(
                contract_name=contract_name,
                sources=verification.sources,
                compiler_version=verification.compiler_version,
                compiler_settings=verification.compiler_settings,
                metadata_settings=verification.compiler_settings,
                contract_fqname=compilation_target,
                compiler_artifact_repo=self.compiler_artifact_repo,
                include_runtime=True,
                compile_wait_seconds=self.compile_wait_seconds,
            )
            if not self._artifact_matches_runtime(
                artifact,
                verification,
                runtime_bytecode,
            ):
                return None
            layout.language = "Solidity"
            layout.compiler_version = verification.compiler_version
            layout.storage_scheme = "solidity"
            layout = self.namespace_parser.promote_exact_erc7201(
                layout,
                compiler_output=artifact.compiler_output,
                sources=verification.sources,
                compiler_version=verification.compiler_version,
                max_slots=self.settings.max_slots_per_contract,
            )
        if not layout.variables or not self._layout_is_exact(layout):
            return None

        return EquivalentLayout.build(
            source_address=Web3.to_checksum_address(twin.code_address),
            layout=layout,
            verification=verification,
            artifact_fingerprint=artifact.fingerprint,
        )

    @staticmethod
    def _vyper_artifact_matches_runtime(
        artifact: RawCompilerArtifact,
        runtime_bytecode: bytes,
    ) -> bool:
        compiled = artifact.compiler_output.get("bytecodeRuntime")
        if not isinstance(compiled, str):
            return False
        clean = compiled.removeprefix("0x")
        return (
            len(clean) % 2 == 0
            and bool(re.fullmatch(r"[0-9a-fA-F]*", clean))
            and bytes.fromhex(clean) == runtime_bytecode
        )

    @staticmethod
    def _layout_is_exact(layout: StorageLayout) -> bool:
        return all(
            variable.provenance == "compiler_layout"
            and variable.confidence == "exact"
            for variable in layout.variables
        ) and all(
            scope.kind in {"default", "erc7201"}
            and scope.provenance == "compiler_layout"
            and scope.confidence == "exact"
            for scope in layout.scopes
        )

    @classmethod
    def _artifact_matches_runtime(
        cls,
        artifact: RawCompilerArtifact,
        verification: VerificationResult,
        runtime_bytecode: bytes,
    ) -> bool:
        contract_output = cls._artifact_contract_output(
            artifact,
            verification,
        )
        deployed = (
            contract_output.get("evm", {}).get("deployedBytecode", {})
            if contract_output
            else {}
        )
        compiled_hex = str(deployed.get("object") or "").removeprefix("0x")
        runtime_hex = runtime_bytecode.hex()
        if not compiled_hex or len(compiled_hex) != len(runtime_hex):
            return False

        if len(runtime_bytecode) < 2:
            return False
        metadata_length = int.from_bytes(runtime_bytecode[-2:], "big")
        metadata_start = len(runtime_bytecode) - metadata_length - 2
        if metadata_length <= 0 or metadata_start < 0:
            return False
        metadata = runtime_bytecode[metadata_start:-2]
        if not any(marker in metadata for marker in (b"ipfs", b"bzzr")):
            return False

        ignored_ranges = cls._deployed_bytecode_ranges(deployed)
        ignored_offsets: set[int] = set()
        for start, length in ignored_ranges:
            end = start + length
            if start < 0 or length <= 0 or end > metadata_start:
                return False
            ignored_offsets.update(range(start, end))

        for offset in range(len(runtime_bytecode)):
            if offset in ignored_offsets:
                continue
            compiled_byte = compiled_hex[offset * 2: offset * 2 + 2]
            if (
                len(compiled_byte) != 2
                or any(character not in "0123456789abcdefABCDEF" for character in compiled_byte)
                or compiled_byte.lower() != runtime_hex[offset * 2: offset * 2 + 2]
            ):
                return False
        return True

    @staticmethod
    def _artifact_contract_output(
        artifact: RawCompilerArtifact,
        verification: VerificationResult,
    ) -> dict | None:
        contracts = artifact.compiler_output.get("contracts", {})
        if verification.compilation_target:
            if len(verification.compilation_target) != 1:
                return None
            filename, name = next(iter(verification.compilation_target.items()))
            output = contracts.get(filename, {}).get(name)
            return output if isinstance(output, dict) else None

        matches = [
            output
            for source_contracts in contracts.values()
            for name, output in source_contracts.items()
            if name == verification.name and isinstance(output, dict)
        ]
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def _deployed_bytecode_ranges(deployed: dict) -> tuple[tuple[int, int], ...]:
        ranges = []
        for references in deployed.get("immutableReferences", {}).values():
            ranges.extend(
                (int(reference["start"]), int(reference["length"]))
                for reference in references
            )
        for source_references in deployed.get("linkReferences", {}).values():
            for references in source_references.values():
                ranges.extend(
                    (int(reference["start"]), int(reference["length"]))
                    for reference in references
                )
        return tuple(ranges)

    async def _read_code(
        self,
        chain_id: int,
        address: str,
        block: int,
    ) -> bytes:
        code = await self.web3_provider.get_code(chain_id, address, block)
        raw = bytes(code)
        return b"" if raw in {b"", b"0x"} else raw

    async def _check_is_contract(
        self, chain_id: int, address: str, block: int
    ) -> bytes:
        """Check if address is a contract and return bytecode."""
        code = await self._read_code(chain_id, address, block)
        if not code:
            raise NotAContractError(address)

        return code

    def _detect_minimal_proxy(self, bytecode: bytes) -> Optional[str]:
        """
        Detect EIP-1167 minimal proxy pattern and extract implementation address.

        Returns the implementation address if detected, None otherwise.
        """
        # The first 45 bytes prove the canonical EIP-1167 control flow.
        # Trailing bytes are unreachable by that runtime and are commonly used
        # for immutable clone arguments.
        if (
            len(bytecode) >= 45
            and bytecode[:10] == EIP1167_PREFIX
            and bytecode[30:45] == EIP1167_SUFFIX
        ):
            impl_bytes = bytecode[10:30]
            try:
                return Web3.to_checksum_address(impl_bytes)
            except Exception:
                pass

        return None

    async def detect_proxy(
        self,
        chain_id: int,
        address: str,
        block: int,
        bytecode: Optional[bytes] = None,
    ) -> Optional[ProxyInfo]:
        """Resolve canonical proxy relationships at one chain state."""
        proxy_address = Web3.to_checksum_address(address)

        if bytecode:
            implementation = self._detect_minimal_proxy(bytecode)
            if implementation and await self._is_valid_proxy_target(
                chain_id,
                proxy_address,
                implementation,
                block,
            ):
                return ProxyInfo(
                    proxy_type="eip1167",
                    implementation_address=implementation,
                    admin_address=None,
                )

        if not bytecode or not self._contains_opcode(bytecode, 0xF4):
            return None

        safe_candidate = self._contains_selector(
            bytecode,
            GNOSIS_SAFE_MASTER_COPY_SELECTOR,
        )
        evidence_slots = [
            EIP1967_IMPL_SLOT,
            EIP1822_SLOT,
            ZEPPELINOS_IMPL_SLOT,
            EIP1967_BEACON_SLOT,
        ]
        if safe_candidate:
            evidence_slots.append(0)
        storage_read = self.web3_provider.get_storage_values(
            chain_id,
            proxy_address,
            evidence_slots,
            block,
        )
        if safe_candidate:
            storage_values, safe_getter_implementation = await asyncio.gather(
                storage_read,
                self._call_address_getter(
                    chain_id,
                    proxy_address,
                    GNOSIS_SAFE_MASTER_COPY_SELECTOR,
                    block,
                ),
            )
        else:
            storage_values = await storage_read
            safe_getter_implementation = None

        try:
            slot_values = {
                slot: bytes.fromhex(value[2:])
                for slot, value in storage_values.items()
            }
        except (AttributeError, ValueError) as exc:
            raise RPCError(
                "eth_getStorageValues",
                "Storage response contained an invalid hexadecimal word",
            ) from exc
        if set(slot_values) != set(evidence_slots):
            raise RPCError(
                "eth_getStorageValues",
                "Storage response omitted proxy evidence",
            )

        safe_slot_implementation = None
        if safe_candidate:
            safe_slot_implementation = self._extract_address(slot_values[0])

        for proxy_type, slot in (
            ("eip1967", EIP1967_IMPL_SLOT),
            ("eip1822", EIP1822_SLOT),
            ("zeppelinos", ZEPPELINOS_IMPL_SLOT),
        ):
            implementation = self._extract_address(slot_values[slot])
            if implementation and await self._is_valid_proxy_target(
                chain_id,
                proxy_address,
                implementation,
                block,
            ):
                return ProxyInfo(
                    proxy_type=proxy_type,
                    implementation_address=implementation,
                    admin_address=None,
                )

        beacon_address = self._extract_address(slot_values[EIP1967_BEACON_SLOT])
        if beacon_address and await self._is_valid_proxy_target(
            chain_id,
            proxy_address,
            beacon_address,
            block,
        ):
            implementation = await self._call_address_getter(
                chain_id,
                beacon_address,
                BEACON_IMPL_SELECTOR,
                block,
            )
            if implementation and await self._is_valid_proxy_target(
                chain_id,
                proxy_address,
                implementation,
                block,
            ):
                return ProxyInfo(
                    proxy_type="beacon",
                    implementation_address=implementation,
                    admin_address=None,
                )

        # Safe's proxy-owned masterCopy() branch returns the singleton in slot
        # zero. The selector literal is only a cheap prefilter; matching the
        # getter and slot at the same block is the proxy proof.
        if (
            safe_slot_implementation
            and safe_getter_implementation
            and safe_slot_implementation.lower()
            == safe_getter_implementation.lower()
            and await self._is_valid_proxy_target(
                chain_id,
                proxy_address,
                safe_slot_implementation,
                block,
            )
        ):
            return ProxyInfo(
                proxy_type="gnosis_safe",
                implementation_address=safe_slot_implementation,
                admin_address=None,
            )

        # Aragon AppProxy and other ERC-897 proxies advertise both methods.
        # The proxyType() check distinguishes the standard from unrelated
        # contracts that happen to expose an implementation() getter.
        if (
            self._contains_selector(bytecode, BEACON_IMPL_SELECTOR)
            and self._contains_selector(bytecode, ERC897_PROXY_TYPE_SELECTOR)
        ):
            implementation, proxy_type_value = await asyncio.gather(
                self._call_address_getter(
                    chain_id,
                    proxy_address,
                    BEACON_IMPL_SELECTOR,
                    block,
                ),
                self._call_uint256_getter(
                    chain_id,
                    proxy_address,
                    ERC897_PROXY_TYPE_SELECTOR,
                    block,
                ),
            )
            if (
                proxy_type_value in {1, 2}
                and implementation
                and await self._is_valid_proxy_target(
                    chain_id,
                    proxy_address,
                    implementation,
                    block,
                )
            ):
                return ProxyInfo(
                    proxy_type="erc897",
                    implementation_address=implementation,
                    admin_address=None,
                )
        return None

    async def _is_valid_proxy_target(
        self,
        chain_id: int,
        proxy_address: str,
        target_address: str,
        block: int,
    ) -> bool:
        if target_address.lower() in {
            ZERO_ADDRESS.lower(),
            proxy_address.lower(),
        }:
            return False
        return bool(await self._read_code(chain_id, target_address, block))

    @staticmethod
    @lru_cache(maxsize=512)  # The same contracts come back in every transaction.
    def _contains_opcode(bytecode: bytes, target: int) -> bool:
        """Find an opcode without treating PUSH data as executable code."""
        offset = 0
        while offset < len(bytecode):
            opcode = bytecode[offset]
            if opcode == target:
                return True
            if 0x60 <= opcode <= 0x7F:
                offset += 1 + opcode - 0x5F
            else:
                offset += 1
        return False

    @staticmethod
    def _contains_selector(bytecode: bytes, selector: str) -> bool:
        """Use a selector literal as a non-evidentiary probing prefilter."""
        target = bytes.fromhex(selector.removeprefix("0x"))
        return target in bytecode

    async def _call_address_getter(
        self,
        chain_id: int,
        address: str,
        selector: str,
        block: int,
    ) -> str | None:
        try:
            result = await self.web3_provider.eth_call(
                chain_id,
                {"to": address, "data": selector},
                block,
            )
        except ExecutionFailedError:
            return None  # An RPC failure is no evidence, so it propagates.
        return self._extract_address(bytes(result))

    async def _call_uint256_getter(
        self,
        chain_id: int,
        address: str,
        selector: str,
        block: int,
    ) -> int | None:
        try:
            result = bytes(
                await self.web3_provider.eth_call(
                    chain_id,
                    {"to": address, "data": selector},
                    block,
                )
            )
        except ExecutionFailedError:
            return None  # An RPC failure is no evidence, so it propagates.
        return int.from_bytes(result, "big") if len(result) == 32 else None

    def _extract_address(self, slot_value: bytes) -> Optional[str]:
        """Extract address from 32-byte slot value (last 20 bytes)."""
        if len(slot_value) != 32 or slot_value[:12] != bytes(12):
            return None

        address_bytes = slot_value[12:32]

        if address_bytes == b"\x00" * 20:
            return None

        try:
            return Web3.to_checksum_address(address_bytes)
        except Exception:
            return None

    def _merge_layouts(
        self, standard_layout: StorageLayout, namespace_layout: StorageLayout
    ) -> StorageLayout:
        """
        Merge a standard storage layout with a namespaced storage layout.

        The standard layout contains variables at sequential slots (0, 1, 2, ...).
        The namespace layout contains variables at high slots (base_slot + offset).

        Returns a combined layout with all variables and types.
        """
        # Combine variables (standard first, then namespace)
        merged_variables = list(standard_layout.variables) + list(namespace_layout.variables)

        # Combine types
        merged_types = dict(standard_layout.types)
        merged_types.update(namespace_layout.types)
        merged_scopes = {
            scope.id: scope
            for scope in standard_layout.scopes + namespace_layout.scopes
        }

        return StorageLayout(
            contract_name=standard_layout.contract_name,
            variables=list({
                (variable.name, variable.slot, variable.offset, variable.type_id): variable
                for variable in merged_variables
            }.values()),
            types=merged_types,
            language=standard_layout.language or namespace_layout.language,
            compiler_version=(
                standard_layout.compiler_version or namespace_layout.compiler_version
            ),
            storage_scheme=(
                standard_layout.storage_scheme or namespace_layout.storage_scheme
            ),
            scopes=list(merged_scopes.values()),
        )
