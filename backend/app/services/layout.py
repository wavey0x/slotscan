"""Layout parser for extracting storage layouts from Solidity and Vyper source code."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import resource
import shutil
import tempfile
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Optional, TypeVar

import solcx
import vvm
from solcx.install import get_executable
from vvm.install import get_executable as get_vyper_executable

from app.config import Settings
from app.models.domain import (
    RawCompilerArtifact,
    StorageLayout,
    StorageType,
    StorageVariable,
)
from app.models.errors import (
    CompilationError,
    CompilationPendingError,
    LayoutNotFoundError,
    UnsupportedCompilerVersionError,
)
from app.services.namespace_storage import (
    ERC7201_HARNESS_CONTRACT,
    ERC7201_HARNESS_SOURCE,
)
from app.services.vyper_types import VyperTypeBuilder, name_interfaces
from app.utils.vyper import (
    SEQUENTIAL_STORAGE,
    parse_vyper_version,
    vyper_storage_policy,
)

if TYPE_CHECKING:
    from app.repositories.compiler_artifacts import CompilerArtifactRepository

# Minimum Solidity version that supports --storage-layout output
MIN_SOLC_VERSION_FOR_LAYOUT = (0, 5, 13)

# Minimum Vyper version that supports -f layout output
MIN_VYPER_VERSION_FOR_LAYOUT = (0, 2, 16)

logger = logging.getLogger(__name__)


class _CompilerOutputTooLarge(Exception):
    pass


@dataclass(frozen=True)
class _Compilation:
    """A running compile, shared by every request that needs its result."""

    started_at: float
    result: asyncio.Future[RawCompilerArtifact]
    task: asyncio.Task[None]


_ArtifactValue = TypeVar("_ArtifactValue")

# The same input would most likely fail again, after as long a compile.
FAILED_COMPILE_REST_SECONDS = 600
MAX_REMEMBERED_FAILURES = 256


def _limit_compiler_process(memory_limit_bytes: int, cpu_limit_seconds: int) -> None:
    """Apply hard resource limits in the compiler child process."""
    try:
        resource.setrlimit(resource.RLIMIT_AS, (memory_limit_bytes, memory_limit_bytes))
    except (OSError, ValueError):
        # RLIMIT_AS is not enforceable on every supported host (notably some
        # macOS configurations). Linux production workers still enforce it.
        pass
    try:
        resource.setrlimit(
            resource.RLIMIT_CPU,
            (cpu_limit_seconds, cpu_limit_seconds),
        )
    except (OSError, ValueError):
        pass


def _flatten_vyper_layout(
    entries: dict,
    prefix: str = "",
) -> Iterator[tuple[str, dict]]:
    """Yield every variable, naming those of initialized modules by path.

    Vyper 0.4 nests module storage as ``{"module": {"variable": {...}}}``.
    """
    for name, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        path = f"{prefix}{name.removeprefix('$.')}"
        if isinstance(entry.get("slot"), int):
            yield path, entry
        else:
            yield from _flatten_vyper_layout(entry, f"{path}.")


def compilers_ready(settings: Settings) -> bool:
    """Whether both languages can be compiled.

    Most contracts resolve without a compiler, so a missing one is easy to miss.
    """
    return settings.allow_compiler_install or bool(
        solcx.get_installed_solc_versions() and vvm.get_installed_vyper_versions()
    )


def _vyper_compile_settings(
    settings: dict | None,
    compiler_version: str,
) -> dict[str, object]:
    """Keep the verified settings that decide imports or storage slots.

    Vyper 0.4 moves the reentrancy lock out of storage from Cancun on, so the
    wrong EVM version shifts every variable by one slot.
    """
    settings = settings or {}
    kept: dict[str, object] = {}
    evm_version = str(settings.get("evmVersion") or "").strip().lower()
    if re.fullmatch(r"[a-z]+", evm_version) and evm_version != "default":
        kept["evmVersion"] = evm_version
    search_paths = settings.get("search_paths")
    version = parse_vyper_version(compiler_version)
    if (
        version is not None
        and version >= (0, 4, 0)
        and isinstance(search_paths, list)
        and search_paths != ["."]
    ):
        kept["search_paths"] = [str(path) for path in search_paths]
    return kept


def _vyper_outputs(include_runtime: bool) -> list[str]:
    """Name the compiler outputs in the order Vyper prints them."""
    return ["layout", "bytecode_runtime"] if include_runtime else ["layout"]


class LayoutParser:
    """Parses Solidity source into storage layout."""

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or Settings()
        self._compilation_semaphore = asyncio.Semaphore(
            self.settings.max_parallel_compilations
        )
        self._compilations: dict[str, _Compilation] = {}
        self._failures: dict[str, tuple[float, str]] = {}

    async def close(self) -> None:
        """Stop the running compilers at shutdown."""
        tasks = [compilation.task for compilation in self._compilations.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._compilations.clear()

    def _remember_failure(self, fingerprint: str, reason: str) -> None:
        self._failures.pop(fingerprint, None)
        self._failures[fingerprint] = (
            asyncio.get_running_loop().time() + FAILED_COMPILE_REST_SECONDS,
            reason,
        )
        if len(self._failures) > MAX_REMEMBERED_FAILURES:
            del self._failures[next(iter(self._failures))]

    def _raise_recent_failure(self, fingerprint: str) -> None:
        until, reason = self._failures.get(fingerprint, (0.0, ""))
        if asyncio.get_running_loop().time() < until:
            raise CompilationError(reason)
        self._failures.pop(fingerprint, None)

    def _start_compilation(
        self,
        fingerprint: str,
        compile_artifact: Callable[[], Awaitable[RawCompilerArtifact]],
        save_artifact: Callable[[RawCompilerArtifact], Awaitable[None]],
    ) -> _Compilation:
        """Compile in a task of its own, so a slow result is kept.

        A compile tied to a request is lost when that request gives up, and the
        next one starts it from the beginning.
        """
        if len(self._compilations) >= self.settings.max_pending_compilations:
            raise CompilationPendingError("Too many compilations are pending")
        loop = asyncio.get_running_loop()
        result: asyncio.Future[RawCompilerArtifact] = loop.create_future()

        async def run() -> None:
            try:
                try:
                    artifact = await compile_artifact()
                except asyncio.CancelledError:
                    result.cancel()
                    raise
                except Exception as exc:
                    logger.info("Compilation %s failed: %s", fingerprint, exc)
                    self._remember_failure(fingerprint, str(exc))
                    result.set_exception(exc)
                    result.exception()  # Every waiter may have left.
                    return
                # Release the waiters first. The save needs a database
                # connection, and they may be holding all of them.
                result.set_result(artifact)
                try:
                    await save_artifact(artifact)
                except Exception as exc:
                    logger.warning(
                        "Failed to save compiler artifact %s: %s", fingerprint, exc
                    )
            finally:
                self._compilations.pop(fingerprint, None)

        compilation = _Compilation(loop.time(), result, asyncio.create_task(run()))
        self._compilations[fingerprint] = compilation
        return compilation

    @staticmethod
    async def _wait_for_compilation(
        compilation: _Compilation,
        wait_seconds: float | None,
    ) -> RawCompilerArtifact:
        """Wait for a compile, counting ``wait_seconds`` from its start.

        A later request therefore does not wait again for a compile that is
        already known to be slow.
        """
        timeout = None
        if wait_seconds is not None:
            elapsed = asyncio.get_running_loop().time() - compilation.started_at
            timeout = max(0.0, wait_seconds - elapsed)
        # Unlike wait_for, this leaves the compile running on timeout or cancel.
        done, _ = await asyncio.wait({compilation.result}, timeout=timeout)
        if not done:
            raise CompilationPendingError("Compilation is still running")
        return compilation.result.result()

    async def _load_or_compile_artifact(
        self,
        *,
        fingerprint: str,
        language: str,
        compiler_version: str,
        pipeline: str,
        standard_input: dict,
        sources: dict[str, str],
        compiler_artifact_repo: CompilerArtifactRepository | None,
        load: Callable[[RawCompilerArtifact], _ArtifactValue],
        compile_artifact: Callable[[], Awaitable[RawCompilerArtifact]],
        compile_wait_seconds: float | None,
    ) -> tuple[_ArtifactValue, RawCompilerArtifact]:
        """Load exact raw compiler output or compile it once for this process.

        Raises ``CompilationPendingError`` when the compile outlasts
        ``compile_wait_seconds``. It keeps running and its result is stored.
        """

        def load_if_valid(
            artifact: RawCompilerArtifact,
        ) -> tuple[_ArtifactValue, RawCompilerArtifact] | None:
            source_hashes = {
                filename: hashlib.sha256(content.encode("utf-8")).hexdigest()
                for filename, content in sorted(sources.items())
            }
            valid_identity = (
                artifact.fingerprint == fingerprint
                and artifact.language == language
                and artifact.compiler_version == compiler_version
                and artifact.pipeline == pipeline
                and artifact.standard_input == standard_input
                and artifact.source_hashes == source_hashes
                and self.artifact_fingerprint(
                    language=artifact.language,
                    compiler_version=artifact.compiler_version,
                    pipeline=artifact.pipeline,
                    standard_input=artifact.standard_input,
                )
                == fingerprint
            )
            if not valid_identity:
                return None
            try:
                return load(artifact), artifact
            except Exception as exc:
                logger.warning(
                    "Ignoring invalid compiler artifact %s: %s",
                    fingerprint,
                    exc,
                )
                return None

        async def read_cached() -> tuple[_ArtifactValue, RawCompilerArtifact] | None:
            if compiler_artifact_repo is None:
                return None
            cached = await compiler_artifact_repo.get(fingerprint)
            return load_if_valid(cached) if cached is not None else None

        async def compile_valid_artifact() -> RawCompilerArtifact:
            artifact = await compile_artifact()
            if load_if_valid(artifact) is None:
                raise CompilationError("Compiler produced an invalid artifact")
            return artifact

        if compiler_artifact_repo is None:
            artifact = await compile_valid_artifact()
        else:
            # A compile stays registered until it is saved, so a miss in both
            # places means that nobody has compiled this input.
            compilation = self._compilations.get(fingerprint)
            if compilation is None:
                cached = await read_cached()
                if cached is not None:
                    return cached
                compilation = self._compilations.get(fingerprint)
            if compilation is None:
                self._raise_recent_failure(fingerprint)
                compilation = self._start_compilation(
                    fingerprint,
                    compile_valid_artifact,
                    compiler_artifact_repo.save_detached,
                )
            artifact = await self._wait_for_compilation(
                compilation, compile_wait_seconds
            )
        loaded = load_if_valid(artifact)
        if loaded is None:
            raise CompilationError("Compiler produced an invalid artifact")
        return loaded

    async def parse(
        self,
        contract_name: str,
        sources: dict[str, str],
        compiler_version: str,
        compiler_settings: Optional[dict] = None,
        metadata_settings: Optional[dict] = None,
        contract_fqname: Optional[str] = None,
        compiler_artifact_repo: CompilerArtifactRepository | None = None,
    ) -> StorageLayout:
        """
        Compile sources and extract storage layout.

        Args:
            contract_name: Name of the target contract
            sources: Dict of filename -> source code
            compiler_version: Exact solc version e.g. "0.8.19"
            compiler_settings: Optimizer settings, etc.
            metadata_settings: Full metadata settings (from Sourcify/Etherscan) to improve fidelity

        Returns:
            Normalized StorageLayout
        """
        layout, _ = await self.parse_with_artifact(
            contract_name=contract_name,
            sources=sources,
            compiler_version=compiler_version,
            compiler_settings=compiler_settings,
            metadata_settings=metadata_settings,
            contract_fqname=contract_fqname,
            compiler_artifact_repo=compiler_artifact_repo,
        )
        return layout

    async def parse_with_artifact(
        self,
        contract_name: str,
        sources: dict[str, str],
        compiler_version: str,
        compiler_settings: Optional[dict] = None,
        metadata_settings: Optional[dict] = None,
        contract_fqname: Optional[str] = None,
        compiler_artifact_repo: CompilerArtifactRepository | None = None,
        include_runtime: bool = False,
        compile_wait_seconds: float | None = None,
    ) -> tuple[StorageLayout, RawCompilerArtifact]:
        standard_input = self.build_solidity_standard_input(
            sources,
            compiler_settings,
            metadata_settings,
            include_runtime=include_runtime,
        )
        pipeline = "solc-standard-json"
        fingerprint = self.artifact_fingerprint(
            language="Solidity",
            compiler_version=compiler_version,
            pipeline=pipeline,
            standard_input=standard_input,
        )

        def load(artifact: RawCompilerArtifact) -> StorageLayout:
            raw_layout = self._extract_layout(
                contract_name,
                artifact.compiler_output,
                contract_fqname,
            )
            return replace(
                self._normalize_layout(raw_layout, contract_name),
                compiler_version=compiler_version,
            )

        async def compile_artifact() -> RawCompilerArtifact:
            solc_output, compiled_input = await self._compile_with_layout(
                sources=sources,
                version=compiler_version,
                settings=compiler_settings,
                metadata_settings=metadata_settings,
                include_runtime=include_runtime,
            )
            if compiled_input != standard_input:
                raise CompilationError("Solidity compiler input changed unexpectedly")
            return self._make_artifact(
                language="Solidity",
                compiler_version=compiler_version,
                pipeline=pipeline,
                standard_input=compiled_input,
                compiler_output=solc_output,
                sources=sources,
            )

        return await self._load_or_compile_artifact(
            fingerprint=fingerprint,
            language="Solidity",
            compiler_version=compiler_version,
            pipeline=pipeline,
            standard_input=standard_input,
            sources=sources,
            compiler_artifact_repo=compiler_artifact_repo,
            load=load,
            compile_artifact=compile_artifact,
            compile_wait_seconds=compile_wait_seconds,
        )

    async def compile_exact_namespace_types(
        self,
        *,
        sources: dict[str, str],
        compiler_version: str,
        compiler_settings: Optional[dict],
        harness_source: str,
        compiler_artifact_repo: CompilerArtifactRepository | None = None,
        compile_wait_seconds: float | None = None,
    ) -> tuple[dict[str, StorageType], dict]:
        """Compile a synthetic harness to obtain compiler-derived namespace types."""
        if ERC7201_HARNESS_SOURCE in sources:
            raise CompilationError(
                f"Verified sources already contain {ERC7201_HARNESS_SOURCE}"
            )
        augmented_sources = dict(sources)
        augmented_sources[ERC7201_HARNESS_SOURCE] = harness_source
        standard_input = self.build_solidity_standard_input(
            augmented_sources,
            compiler_settings,
            compiler_settings,
        )
        pipeline = "solc-erc7201-harness"
        fingerprint = self.artifact_fingerprint(
            language="Solidity",
            compiler_version=compiler_version,
            pipeline=pipeline,
            standard_input=standard_input,
        )

        def load(
            artifact: RawCompilerArtifact,
        ) -> tuple[dict[str, StorageType], dict]:
            compiler_output = artifact.compiler_output
            raw_layout = (
                compiler_output.get("contracts", {})
                .get(ERC7201_HARNESS_SOURCE, {})
                .get(ERC7201_HARNESS_CONTRACT, {})
                .get("storageLayout")
            )
            if not isinstance(raw_layout, dict):
                raise LayoutNotFoundError(ERC7201_HARNESS_CONTRACT)
            raw_types = raw_layout.get("types") or {}
            if not raw_layout.get("storage") or not raw_types:
                raise CompilationError(
                    "Namespace harness produced no compiler storage types"
                )
            return self._parse_types(raw_types), compiler_output

        async def compile_artifact() -> RawCompilerArtifact:
            compiler_output, compiled_input = await self._compile_with_layout(
                sources=augmented_sources,
                version=compiler_version,
                settings=compiler_settings,
                metadata_settings=compiler_settings,
            )
            if compiled_input != standard_input:
                raise CompilationError(
                    "Namespace harness compiler input changed unexpectedly"
                )
            return self._make_artifact(
                language="Solidity",
                compiler_version=compiler_version,
                pipeline=pipeline,
                standard_input=compiled_input,
                compiler_output=compiler_output,
                sources=augmented_sources,
            )

        (namespace_types, compiler_output), _ = (
            await self._load_or_compile_artifact(
                fingerprint=fingerprint,
                language="Solidity",
                compiler_version=compiler_version,
                pipeline=pipeline,
                standard_input=standard_input,
                sources=augmented_sources,
                compiler_artifact_repo=compiler_artifact_repo,
                load=load,
                compile_artifact=compile_artifact,
                compile_wait_seconds=compile_wait_seconds,
            )
        )
        return namespace_types, compiler_output

    def parse_from_raw_layout(self, contract_name: str, raw_layout: dict) -> StorageLayout:
        """
        Parse storage layout from a raw solc storageLayout payload.

        This expects a dict with "storage" and "types" keys, as emitted by solc/Sourcify.
        """
        return self._normalize_layout(raw_layout, contract_name)

    async def _ensure_solc_version(self, version: str) -> str:
        """Ensure the required solc version is installed."""
        normalized = self._normalize_version(version)

        installed = await asyncio.to_thread(solcx.get_installed_solc_versions)
        installed_strs = [str(v) for v in installed]

        if normalized not in installed_strs:
            if not self.settings.allow_compiler_install:
                raise CompilationError(
                    f"solc {normalized} is not preinstalled and request-time installation is disabled"
                )
            if len(installed_strs) >= self.settings.max_installed_compilers:
                raise CompilationError(
                    "Compiler cache is at its configured version limit "
                    f"({self.settings.max_installed_compilers})"
                )
            try:
                logger.info(f"Installing solc {normalized}")
                async with self._compilation_semaphore:
                    await asyncio.wait_for(
                        asyncio.to_thread(solcx.install_solc, normalized),
                        timeout=self.settings.compiler_timeout_seconds,
                    )
            except Exception as e:
                raise CompilationError(f"Failed to install solc {normalized}: {e}")

        return normalized

    def _normalize_version(self, version: str) -> str:
        """
        Normalize compiler version string.

        Examples:
            "v0.8.19+commit.7dd6d404" -> "0.8.19"
            "0.8.19" -> "0.8.19"
        """
        # Remove 'v' prefix
        if version.startswith("v"):
            version = version[1:]

        # Remove commit hash
        if "+" in version:
            version = version.split("+")[0]

        # Validate format
        parts = version.split(".")
        if len(parts) < 2:
            raise CompilationError(f"Invalid compiler version: {version}")

        # Ensure we have at least 3 parts
        if len(parts) == 2:
            version = version + ".0"

        return version

    def _parse_version_tuple(self, version: str) -> tuple[int, int, int]:
        """Parse a normalized version string into a tuple for comparison."""
        parts = version.split(".")
        try:
            return (int(parts[0]), int(parts[1]), int(parts[2]) if len(parts) > 2 else 0)
        except (ValueError, IndexError):
            return (0, 0, 0)

    def solc_reports_layout(self, version: str) -> bool:
        """Whether this Solidity version can output a storage layout."""
        return (
            self._parse_version_tuple(self._normalize_version(version))
            >= MIN_SOLC_VERSION_FOR_LAYOUT
        )

    async def _compile_with_layout(
        self,
        sources: dict[str, str],
        version: str,
        settings: Optional[dict],
        metadata_settings: Optional[dict] = None,
        include_runtime: bool = False,
    ) -> tuple[dict, dict]:
        """Compile sources with storageLayout output enabled."""
        normalized_version = await self._ensure_solc_version(version)

        # Check if this Solidity version supports storage layout output
        if not self.solc_reports_layout(normalized_version):
            raise UnsupportedCompilerVersionError(normalized_version)

        standard_input = self.build_solidity_standard_input(
            sources,
            settings,
            metadata_settings,
            include_runtime=include_runtime,
        )

        try:
            async with self._compilation_semaphore:
                output = await self._run_solc_standard_json(
                    normalized_version,
                    standard_input,
                )
        except asyncio.TimeoutError as e:
            raise CompilationError("Solidity compilation timed out") from e
        except Exception as e:
            raise CompilationError(f"Compilation failed: {e}")

        # Check for errors
        if "errors" in output:
            errors = [e for e in output["errors"] if e.get("severity") == "error"]
            if errors:
                error_msgs = [e.get("message", str(e)) for e in errors]
                raise CompilationError(f"Compilation errors: {error_msgs}")

        return output, standard_input

    async def _run_solc_standard_json(
        self,
        version: str,
        standard_input: dict,
    ) -> dict:
        executable = get_executable(version)
        memory_limit = self.settings.compiler_memory_limit_mb * 1024 * 1024
        process = await asyncio.create_subprocess_exec(
            str(executable),
            "--standard-json",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            preexec_fn=lambda: _limit_compiler_process(
                memory_limit,
                self.settings.compiler_timeout_seconds,
            ),
        )
        stdout_task = asyncio.create_task(
            self._read_compiler_stream(
                process.stdout,
                self.settings.max_compiler_stdout_bytes,
                "stdout",
            )
        )
        stderr_task = asyncio.create_task(
            self._read_compiler_stream(
                process.stderr,
                self.settings.max_compiler_stderr_bytes,
                "stderr",
            )
        )

        async def run_compiler() -> tuple[bytes, bytes]:
            payload = json.dumps(
                standard_input,
                separators=(",", ":"),
            ).encode("utf-8")
            process.stdin.write(payload)
            await process.stdin.drain()
            process.stdin.close()
            await process.stdin.wait_closed()
            stdout, stderr = await asyncio.gather(stdout_task, stderr_task)
            await process.wait()
            return stdout, stderr

        try:
            stdout, stderr = await asyncio.wait_for(
                run_compiler(),
                timeout=self.settings.compiler_timeout_seconds,
            )
        except asyncio.TimeoutError:
            await self._stop_compiler_process(process, stdout_task, stderr_task)
            raise
        except asyncio.CancelledError:
            await self._stop_compiler_process(process, stdout_task, stderr_task)
            raise
        except _CompilerOutputTooLarge as exc:
            await self._stop_compiler_process(process, stdout_task, stderr_task)
            raise CompilationError(str(exc)) from exc
        except Exception:
            await self._stop_compiler_process(process, stdout_task, stderr_task)
            raise
        if process.returncode != 0:
            raise CompilationError(
                "Solidity compiler process failed: "
                + stderr.decode("utf-8", errors="replace")[:4000]
            )
        try:
            output_start = stdout.index(b"{")
            return json.loads(stdout[output_start:])
        except (ValueError, json.JSONDecodeError) as exc:
            raise CompilationError("Solidity compiler returned invalid JSON") from exc

    @staticmethod
    async def _read_compiler_stream(
        stream: asyncio.StreamReader,
        limit: int,
        name: str,
    ) -> bytes:
        chunks = []
        total = 0
        while chunk := await stream.read(64 * 1024):
            total += len(chunk)
            if total > limit:
                raise _CompilerOutputTooLarge(
                    f"Compiler {name} exceeded {limit} bytes"
                )
            chunks.append(chunk)
        return b"".join(chunks)

    @staticmethod
    async def _stop_compiler_process(
        process: asyncio.subprocess.Process,
        *reader_tasks: asyncio.Task,
    ) -> None:
        if process.returncode is None:
            process.kill()
        for task in reader_tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*reader_tasks, return_exceptions=True)
        await process.wait()

    def build_solidity_standard_input(
        self,
        sources: dict[str, str],
        settings: Optional[dict],
        metadata_settings: Optional[dict] = None,
        *,
        include_runtime: bool = False,
    ) -> dict:
        """Build the canonical compiler input used for fingerprinting/compilation.

        A layout needs only analysis. Generating the runtime code as well can
        take a large contract from under a second to most of a minute.
        """
        source_size = sum(len(content.encode("utf-8")) for content in sources.values())
        if source_size > self.settings.max_compilation_input_bytes:
            raise CompilationError(
                "Compiler input is "
                f"{source_size} bytes; limit is {self.settings.max_compilation_input_bytes}"
            )

        std_settings: dict = {
            "outputSelection": {
                "*": {
                    "*": [
                        "storageLayout",
                        "transientStorageLayout",
                        "metadata",
                        *(
                            (
                                "evm.deployedBytecode.object",
                                "evm.deployedBytecode.immutableReferences",
                                "evm.deployedBytecode.linkReferences",
                            )
                            if include_runtime
                            else ()
                        ),
                    ],
                    "": ["ast"],
                }
            }
        }

        # Merge full metadata settings if available (more complete than partial settings)
        # Filter out keys that solc doesn't accept as input or may be malformed:
        # - outputSelection: we set our own
        # - compilationTarget: metadata-only, not an input setting
        # - libraries: Sourcify format may not match solc input format
        if metadata_settings:
            excluded_keys = {"outputSelection", "compilationTarget", "libraries"}
            std_settings.update({k: v for k, v in metadata_settings.items() if k not in excluded_keys})

        # Merge partial settings (optimizer/evmVersion/remappings)
        # Note: libraries are excluded due to format incompatibility with solc input
        if settings:
            if "optimizer" in settings:
                std_settings["optimizer"] = settings["optimizer"]
            if "evmVersion" in settings:
                std_settings["evmVersion"] = settings["evmVersion"]
            if "remappings" in settings:
                std_settings["remappings"] = settings["remappings"]

        standard_input = {
            "language": "Solidity",
            "sources": {
                filename: {"content": content} for filename, content in sources.items()
            },
            "settings": std_settings,
        }
        return standard_input

    def artifact_fingerprint(
        self,
        *,
        language: str,
        compiler_version: str,
        pipeline: str,
        standard_input: dict,
    ) -> str:
        fingerprint_input = {
            "language": language,
            "compiler_version": compiler_version,
            "pipeline": pipeline,
            "standard_input": standard_input,
        }
        return hashlib.sha256(
            json.dumps(
                fingerprint_input,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

    def _make_artifact(
        self,
        *,
        language: str,
        compiler_version: str,
        pipeline: str,
        standard_input: dict,
        compiler_output: dict,
        sources: dict[str, str],
    ) -> RawCompilerArtifact:
        source_hashes = {
            filename: hashlib.sha256(content.encode("utf-8")).hexdigest()
            for filename, content in sorted(sources.items())
        }
        fingerprint = self.artifact_fingerprint(
            language=language,
            compiler_version=compiler_version,
            pipeline=pipeline,
            standard_input=standard_input,
        )
        return RawCompilerArtifact(
            fingerprint=fingerprint,
            language=language,
            compiler_version=compiler_version,
            pipeline=pipeline,
            standard_input=standard_input,
            compiler_output=compiler_output,
            source_hashes=source_hashes,
        )

    def _extract_layout(self, contract_name: str, solc_output: dict, contract_fqname: Optional[str] = None) -> dict:
        """Find and extract storageLayout for target contract."""
        if contract_fqname and ":" in contract_fqname:
            filename, name = contract_fqname.rsplit(":", 1)
            contract_output = (
                solc_output.get("contracts", {})
                .get(filename, {})
                .get(name)
            )
            if contract_output and "storageLayout" in contract_output:
                return contract_output["storageLayout"]
            raise LayoutNotFoundError(contract_fqname)

        matches = [
            (filename, contracts[contract_name]["storageLayout"])
            for filename, contracts in sorted(
                solc_output.get("contracts", {}).items()
            )
            if contract_name in contracts
            and "storageLayout" in contracts[contract_name]
        ]
        if len(matches) == 1:
            return matches[0][1]
        if len(matches) > 1:
            filenames = ", ".join(filename for filename, _ in matches)
            raise CompilationError(
                f"Ambiguous contract name {contract_name}: {filenames}"
            )

        raise LayoutNotFoundError(contract_name)

    def _normalize_layout(self, raw_layout: dict, contract_name: str) -> StorageLayout:
        """Convert solc storageLayout output to our internal schema."""
        raw_types = raw_layout.get("types", {}) or {}
        types = self._parse_types(raw_types)
        variables = self._parse_variables(raw_layout.get("storage", []), types)

        # Get contract name from first variable's contract field if available
        if raw_layout.get("storage"):
            first_var = raw_layout["storage"][0]
            contract_field = first_var.get("contract", "")
            if ":" in contract_field:
                contract_name = contract_field.split(":")[-1]

        return StorageLayout(
            contract_name=contract_name,
            variables=variables,
            types=types,
            language="Solidity",
            storage_scheme="solidity",
        )

    def _parse_types(self, raw_types: dict) -> dict[str, StorageType]:
        """Parse type definitions from solc output."""
        types = {}

        for type_id, type_def in raw_types.items():
            encoding = type_def.get("encoding", "inplace")
            label = type_def.get("label", type_id)
            num_bytes_str = type_def.get("numberOfBytes", "0")
            num_bytes = int(num_bytes_str) if num_bytes_str else None

            kind = self._infer_kind(type_id, encoding)

            storage_type = StorageType(
                id=type_id,
                label=label,
                kind=kind,
                encoding=encoding,
                num_bytes=num_bytes,
                base_type=type_def.get("base"),
                element_type=None,
                array_length=None,
                key_type=None,
                value_type=None,
                members=None,
            )

            # Parse type-specific fields
            if encoding == "mapping":
                storage_type.key_type = type_def.get("key")
                storage_type.value_type = type_def.get("value")

            elif encoding == "dynamic_array":
                storage_type.element_type = type_def.get("base")

            elif type_id.startswith("t_array"):
                storage_type.element_type = type_def.get("base")
                storage_type.array_length = self._parse_array_length(type_id)

            elif "members" in type_def:
                storage_type.members = self._parse_struct_members(
                    type_def["members"], raw_types
                )

            types[type_id] = storage_type

        return types

    def _infer_kind(self, type_id: str, encoding: str) -> str:
        """Infer the kind of type from ID and encoding."""
        if encoding == "mapping":
            return "mapping"
        elif encoding == "dynamic_array":
            return "array"
        elif type_id.startswith("t_array"):
            return "array"
        elif type_id.startswith("t_struct"):
            return "struct"
        elif type_id.startswith("t_contract"):
            return "contract"
        else:
            return "value"

    def _parse_array_length(self, type_id: str) -> Optional[int]:
        """Extract array length from type ID like 't_array(t_uint256)10_storage'."""
        match = re.search(r"\)(\d+)(?:_storage)?$", type_id)
        if match:
            return int(match.group(1))
        return None

    def _parse_struct_members(
        self, raw_members: list[dict], all_types: dict
    ) -> list[StorageVariable]:
        """Parse struct member definitions into StorageVariables."""
        members = []
        for member in raw_members:
            member_type = member.get("type", "")
            type_info = all_types.get(member_type, {})
            num_bytes = int(type_info.get("numberOfBytes", 32))

            members.append(
                StorageVariable(
                    name=member.get("label", ""),
                    slot=int(member.get("slot", 0)),
                    offset=int(member.get("offset", 0)),
                    size=num_bytes,
                    type_id=member_type,
                    label=type_info.get("label", member_type),
                )
            )
        return members

    def _parse_variables(
        self, raw_storage: list[dict], types: dict[str, StorageType]
    ) -> list[StorageVariable]:
        """Parse storage variables from solc output."""
        variables = []

        for var in raw_storage:
            type_id = var.get("type", "")
            type_info = types.get(type_id)

            variables.append(
                StorageVariable(
                    name=var.get("label", ""),
                    slot=int(var.get("slot", 0)),
                    offset=int(var.get("offset", 0)),
                    size=(type_info.num_bytes or 32) if type_info else 32,
                    type_id=type_id,
                    label=type_info.label if type_info else type_id,
                )
            )

        return variables

    # --- Vyper Support ---

    async def parse_vyper(
        self,
        contract_name: str,
        sources: dict[str, str],
        compiler_version: str,
        entry_source: Optional[str] = None,
        compiler_settings: dict | None = None,
        compiler_artifact_repo: CompilerArtifactRepository | None = None,
    ) -> StorageLayout:
        """
        Compile Vyper sources and extract storage layout.

        Args:
            contract_name: Name of the target contract
            sources: Dict of filename -> source code (should contain .vy files)
            compiler_version: Vyper version e.g. "0.3.10+commit.91361694"

        Returns:
            Normalized StorageLayout
        """
        layout, _ = await self.parse_vyper_with_artifact(
            contract_name,
            sources,
            compiler_version,
            entry_source=entry_source,
            compiler_settings=compiler_settings,
            compiler_artifact_repo=compiler_artifact_repo,
        )
        return layout

    async def parse_vyper_with_artifact(
        self,
        contract_name: str,
        sources: dict[str, str],
        compiler_version: str,
        entry_source: Optional[str] = None,
        compiler_settings: dict | None = None,
        compiler_artifact_repo: CompilerArtifactRepository | None = None,
        include_runtime: bool = False,
        compile_wait_seconds: float | None = None,
    ) -> tuple[StorageLayout, RawCompilerArtifact]:
        """Compile Vyper sources, with runtime code only when it is compared.

        A layout needs only analysis. Generating code can take a large contract
        most of a minute.
        """
        vy_files = {k: v for k, v in sources.items() if k.endswith(".vy")}
        if not vy_files:
            raise CompilationError("No .vy files found in sources")

        if entry_source:
            if entry_source not in vy_files:
                raise CompilationError(
                    f"Vyper entry source not found: {entry_source}"
                )
            main_file = entry_source
        elif len(vy_files) == 1:
            main_file = next(iter(vy_files))
        else:
            filenames = ", ".join(sorted(vy_files))
            raise CompilationError(
                f"Ambiguous Vyper entry source: {filenames}"
            )
        compile_settings = _vyper_compile_settings(
            compiler_settings, compiler_version
        )
        standard_input = {
            "language": "Vyper",
            "sources": {
                filename: {"content": content}
                for filename, content in sources.items()
            },
            "settings": {
                **compile_settings,
                "compilationTarget": main_file,
                "outputSelection": _vyper_outputs(include_runtime),
            },
        }
        pipeline = "vvm-layout"
        fingerprint = self.artifact_fingerprint(
            language="Vyper",
            compiler_version=compiler_version,
            pipeline=pipeline,
            standard_input=standard_input,
        )

        def load(artifact: RawCompilerArtifact) -> StorageLayout:
            raw_layout = artifact.compiler_output.get("storageLayout")
            runtime_bytecode = artifact.compiler_output.get("bytecodeRuntime")
            if not isinstance(raw_layout, dict) or (
                include_runtime and not isinstance(runtime_bytecode, str)
            ):
                raise CompilationError("Vyper compiler artifact is malformed")

            layout = self._normalize_vyper_layout(
                raw_layout,
                contract_name,
                sources=sources,
                compiler_version=compiler_version,
            )

            version = parse_vyper_version(compiler_version)
            if version is not None and version >= (0, 4, 0):
                return layout

            # Vyper's layout output provides authoritative slots but older output
            # versions expose incomplete type structure (and collapse duplicate
            # pre-0.3.1 lock names). Enrich those positions with the verified
            # source schema while retaining compiler slots as the authority.
            from app.services.namespace_storage import NamespaceStorageParser

            inferred = NamespaceStorageParser().parse_vyper_storage(
                sources,
                contract_name,
                compiler_version,
            )
            if not inferred:
                return layout

            compiled_by_name = {
                variable.name: variable for variable in layout.variables
            }
            name_counts = {
                name: sum(
                    variable.name == name for variable in inferred.variables
                )
                for name in {variable.name for variable in inferred.variables}
            }
            enriched_variables = []
            for variable in inferred.variables:
                compiled = compiled_by_name.get(variable.name)
                is_lock = variable.name.startswith("nonreentrant.")
                duplicate_lock = is_lock and name_counts[variable.name] > 1
                if compiled is None and not is_lock:
                    continue  # The compiler gave this declaration no storage.
                if compiled and not duplicate_lock:
                    enriched_variables.append(
                        replace(
                            variable,
                            slot=compiled.slot,
                            provenance="compiler_layout",
                            confidence="exact",
                        )
                    )
                else:
                    enriched_variables.append(variable)
            inferred_names = {variable.name for variable in inferred.variables}
            enriched_variables.extend(
                variable
                for variable in layout.variables
                if variable.name not in inferred_names
            )
            return StorageLayout(
                contract_name=contract_name,
                variables=enriched_variables,
                types=inferred.types,
                language="Vyper",
                compiler_version=compiler_version,
                storage_scheme=SEQUENTIAL_STORAGE,
            )

        async def compile_artifact() -> RawCompilerArtifact:
            raw_layout, runtime_bytecode = await self._compile_vyper_with_layout(
                sources=sources,
                entry_source=main_file,
                version=compiler_version,
                compile_settings=compile_settings,
                include_runtime=include_runtime,
            )
            return self._make_artifact(
                language="Vyper",
                compiler_version=compiler_version,
                pipeline=pipeline,
                standard_input=standard_input,
                compiler_output={
                    "storageLayout": raw_layout,
                    **(
                        {"bytecodeRuntime": runtime_bytecode}
                        if include_runtime
                        else {}
                    ),
                },
                sources=sources,
            )

        return await self._load_or_compile_artifact(
            fingerprint=fingerprint,
            language="Vyper",
            compiler_version=compiler_version,
            pipeline=pipeline,
            standard_input=standard_input,
            sources=sources,
            compiler_artifact_repo=compiler_artifact_repo,
            load=load,
            compile_artifact=compile_artifact,
            compile_wait_seconds=compile_wait_seconds,
        )

    async def _compile_vyper_with_layout(
        self,
        sources: dict[str, str],
        entry_source: str,
        version: str,
        compile_settings: dict[str, object],
        include_runtime: bool,
    ) -> tuple[dict, str | None]:
        """
        Compile Vyper source and get storage layout.

        Uses vvm (Vyper Version Manager) to ensure correct version is used.
        Falls back to system vyper if vvm is not available.
        """
        normalized_version = self._normalize_vyper_version(version)

        input_bytes = sum(
            len(content.encode("utf-8"))
            for content in sources.values()
        )
        if input_bytes > self.settings.max_compilation_input_bytes:
            raise CompilationError(
                f"Compiler input exceeds {self.settings.max_compilation_input_bytes} bytes"
            )

        # Check if this Vyper version supports storage layout output
        version_tuple = self._parse_version_tuple(normalized_version)
        if version_tuple < MIN_VYPER_VERSION_FOR_LAYOUT:
            raise UnsupportedCompilerVersionError(
                normalized_version,
                min_version="0.2.16 (Vyper)"
            )

        # Try using vvm first (preferred - handles version management)
        try:
            # Ensure version is installed
            installed = await asyncio.to_thread(vvm.get_installed_vyper_versions)
            installed_strs = [str(v) for v in installed]
            logger.info(f"vvm installed versions: {installed_strs[:5]}...")

            if normalized_version not in installed_strs:
                if not self.settings.allow_compiler_install:
                    raise CompilationError(
                        f"Vyper {normalized_version} is not preinstalled and request-time installation is disabled"
                    )
                if len(installed_strs) >= self.settings.max_installed_compilers:
                    raise CompilationError(
                        "Compiler cache is at its configured version limit "
                        f"({self.settings.max_installed_compilers})"
                    )
                logger.info(f"Installing Vyper {normalized_version} via vvm")
                async with self._compilation_semaphore:
                    await asyncio.wait_for(
                        asyncio.to_thread(vvm.install_vyper, normalized_version),
                        timeout=self.settings.compiler_timeout_seconds,
                    )

            logger.info(
                "Compiling Vyper %s layout for %s using vvm",
                normalized_version,
                entry_source,
            )
            async with self._compilation_semaphore:
                outputs = await self._run_vyper_outputs(
                    str(get_vyper_executable(normalized_version)),
                    sources,
                    entry_source,
                    compile_settings,
                    include_runtime,
                )
            logger.info(
                "Vyper compilation returned %s layout variables",
                len(outputs[0]),
            )
            return outputs

        except CompilationError:
            raise
        except asyncio.TimeoutError as e:
            raise CompilationError("Vyper installation timed out") from e
        except Exception as e:
            logger.warning(f"vvm compilation failed: {type(e).__name__}: {e}, falling back to system vyper")
            import traceback
            logger.warning(f"vvm traceback: {traceback.format_exc()}")

        executable = shutil.which("vyper")
        if not executable:
            raise CompilationError(
                "Vyper compiler not found. Install with: pip install vyper vvm"
            )
        version_process = await asyncio.create_subprocess_exec(
            executable,
            "--version",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                version_process.communicate(),
                timeout=self.settings.compiler_timeout_seconds,
            )
        except asyncio.TimeoutError as exc:
            version_process.kill()
            await version_process.wait()
            raise CompilationError("Vyper version check timed out") from exc
        actual_version = parse_vyper_version(
            (stdout or stderr).decode("utf-8", errors="replace")
        )
        expected_version = parse_vyper_version(normalized_version)
        if version_process.returncode != 0 or actual_version != expected_version:
            actual_label = (
                ".".join(str(part) for part in actual_version)
                if actual_version
                else "unknown"
            )
            raise CompilationError(
                "System Vyper version mismatch: requested "
                f"{normalized_version}, found {actual_label}"
            )
        async with self._compilation_semaphore:
            return await self._run_vyper_outputs(
                executable,
                sources,
                entry_source,
                compile_settings,
                include_runtime,
            )

    async def _run_vyper_outputs(
        self,
        executable: str,
        sources: dict[str, str],
        entry_source: str,
        compile_settings: dict[str, object],
        include_runtime: bool,
    ) -> tuple[dict, str | None]:
        outputs = _vyper_outputs(include_runtime)
        with tempfile.TemporaryDirectory() as tmpdir:
            source_root = Path(tmpdir)
            try:
                for filename, content in sources.items():
                    source_path = self._vyper_source_path(source_root, filename)
                    source_path.parent.mkdir(parents=True, exist_ok=True)
                    source_path.write_text(content, encoding="utf-8")
                source_path = self._vyper_source_path(source_root, entry_source)
                options = self._vyper_options(source_root, compile_settings)
            except OSError as exc:
                raise CompilationError(
                    "Failed to stage Vyper source tree"
                ) from exc
            memory_limit = self.settings.compiler_memory_limit_mb * 1024 * 1024
            process = await asyncio.create_subprocess_exec(
                executable,
                *options,
                "-f",
                ",".join(outputs),
                str(source_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                preexec_fn=lambda: _limit_compiler_process(
                    memory_limit,
                    self.settings.compiler_timeout_seconds,
                ),
            )
            stdout_task = asyncio.create_task(
                self._read_compiler_stream(
                    process.stdout,
                    self.settings.max_compiler_stdout_bytes,
                    "stdout",
                )
            )
            stderr_task = asyncio.create_task(
                self._read_compiler_stream(
                    process.stderr,
                    self.settings.max_compiler_stderr_bytes,
                    "stderr",
                )
            )
            try:
                stdout, stderr = await asyncio.wait_for(
                    self._wait_for_compiler_output(
                        process,
                        stdout_task,
                        stderr_task,
                    ),
                    timeout=self.settings.compiler_timeout_seconds,
                )
            except asyncio.TimeoutError as exc:
                await self._stop_compiler_process(
                    process,
                    stdout_task,
                    stderr_task,
                )
                raise CompilationError("Vyper compilation timed out") from exc
            except asyncio.CancelledError:
                await self._stop_compiler_process(
                    process,
                    stdout_task,
                    stderr_task,
                )
                raise
            except _CompilerOutputTooLarge as exc:
                await self._stop_compiler_process(
                    process,
                    stdout_task,
                    stderr_task,
                )
                raise CompilationError(str(exc)) from exc
            except Exception:
                await self._stop_compiler_process(
                    process,
                    stdout_task,
                    stderr_task,
                )
                raise
            if process.returncode != 0:
                raise CompilationError(
                    "Vyper compilation failed: "
                    + stderr.decode("utf-8", errors="replace")[:4000]
                )
            try:
                output_lines = [
                    line.strip()
                    for line in stdout.decode("utf-8").splitlines()
                    if line.strip()
                ]
                if len(output_lines) != len(outputs):
                    raise ValueError(f"expected {' and '.join(outputs)}")
                layout = json.loads(output_lines[0])
                runtime_bytecode = None
                if include_runtime:
                    runtime_bytecode = output_lines[1].lower()
                    if not re.fullmatch(r"0x[0-9a-f]*", runtime_bytecode):
                        raise ValueError("invalid runtime bytecode")
            except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
                raise CompilationError("Failed to parse Vyper compiler output") from exc
            if "storage_layout" in layout:
                layout = layout["storage_layout"]
            if not isinstance(layout, dict):
                raise CompilationError("Unexpected Vyper layout format")
            return layout, runtime_bytecode

    @staticmethod
    def _vyper_source_path(source_root: Path, filename: str) -> Path:
        """Resolve one provider path inside an isolated Vyper source root."""
        if (
            not filename
            or "\\" in filename
            or "\x00" in filename
            or any(part in {"", ".", ".."} for part in filename.split("/"))
        ):
            raise CompilationError(f"Invalid Vyper source path: {filename!r}")
        relative = PurePosixPath(filename)
        if relative.is_absolute():
            raise CompilationError(f"Invalid Vyper source path: {filename!r}")
        resolved = source_root.joinpath(*relative.parts)
        if not resolved.is_relative_to(source_root):
            raise CompilationError(f"Invalid Vyper source path: {filename!r}")
        return resolved

    @classmethod
    def _vyper_options(
        cls,
        source_root: Path,
        compile_settings: dict[str, object],
    ) -> list[str]:
        # Vyper gives the last search path precedence, as the verified list does.
        roots = [source_root]
        for name in compile_settings.get("search_paths", []):
            try:
                path = (
                    source_root
                    if name == "."
                    else cls._vyper_source_path(source_root, name)
                )
            except CompilationError:
                continue  # A folder outside the verified sources holds none of them.
            if path.is_dir():
                roots = [root for root in roots if root != path] + [path]
        options = [option for root in roots for option in ("-p", str(root))]
        if evm_version := compile_settings.get("evmVersion"):
            options += ["--evm-version", str(evm_version)]
        return options

    @staticmethod
    async def _wait_for_compiler_output(
        process: asyncio.subprocess.Process,
        stdout_task: asyncio.Task,
        stderr_task: asyncio.Task,
    ) -> tuple[bytes, bytes]:
        stdout, stderr = await asyncio.gather(stdout_task, stderr_task)
        await process.wait()
        return stdout, stderr

    def _normalize_vyper_version(self, version: str) -> str:
        """
        Normalize Vyper version string.

        Examples:
            "vyper:0.2.4" -> "0.2.4"  (Etherscan format)
            "0.3.10+commit.91361694" -> "0.3.10"
            "v0.3.10" -> "0.3.10"
        """
        # Handle Etherscan format: "vyper:0.2.4"
        if version.lower().startswith("vyper:"):
            version = version.split(":", 1)[1]
        if version.startswith("v"):
            version = version[1:]
        if "+" in version:
            version = version.split("+")[0]
        return version

    def _normalize_vyper_layout(
        self,
        raw_layout: dict,
        contract_name: str,
        *,
        sources: dict[str, str],
        compiler_version: str | None = None,
    ) -> StorageLayout:
        """Convert ``vyper -f layout`` output to a storage layout.

        The compiler decides every slot. Sources only explain what a type
        contains, and a description whose width disagrees with the compiler's
        ``n_slots`` is dropped, which leaves the variable named but undecoded.
        """
        builder = VyperTypeBuilder(
            (
                content
                for filename, content in sources.items()
                if filename.endswith((".vy", ".vyi"))
            ),
            vyper_storage_policy(compiler_version),
        )
        variables = []
        unexplained: dict[str, StorageType] = {}
        for name, entry in _flatten_vyper_layout(raw_layout):
            declared = name_interfaces(str(entry.get("type", "unknown")))
            reported = entry.get("n_slots")
            try:
                type_id, slots = builder.add(declared, strict=True)
                label = type_id
            except ValueError:
                slots = None
            if slots is None or reported not in {None, slots}:
                slots = reported or 1
                label = declared
                type_id = declared if reported is None else f"{declared} ({slots} slots)"
                # A struct without members reads as "contents unknown".
                unexplained[type_id] = StorageType(
                    type_id,
                    declared,
                    "struct",
                    "inplace",
                    num_bytes=slots * 32,
                    members=[],
                )
            variables.append(
                StorageVariable(
                    name=name,
                    slot=entry["slot"],
                    offset=0,  # Vyper never shares a slot between variables.
                    size=slots * 32,
                    type_id=type_id,
                    label=label,
                )
            )
        variables.sort(key=lambda variable: variable.slot)

        return StorageLayout(
            contract_name=contract_name,
            variables=variables,
            types={**builder.types, **unexplained},
            language="Vyper",
            compiler_version=compiler_version,
            storage_scheme=SEQUENTIAL_STORAGE,
        )

