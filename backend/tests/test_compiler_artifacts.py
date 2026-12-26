import asyncio
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.config import Settings
from app.models.errors import CompilationError, CompilationPendingError
from app.services.namespace_storage import (
    ERC7201_HARNESS_CONTRACT,
    ERC7201_HARNESS_SOURCE,
)
from app.services.layout import LayoutParser


class _FakeReader:
    def __init__(self, data):
        self.data = data
        self.offset = 0

    async def read(self, size):
        chunk = self.data[self.offset : self.offset + size]
        self.offset += len(chunk)
        return chunk


class _FakeStdin:
    def __init__(self):
        self.data = b""

    def write(self, data):
        self.data += data

    async def drain(self):
        return None

    def close(self):
        return None

    async def wait_closed(self):
        return None


class _FakeProcess:
    def __init__(self, stdout, stderr=b""):
        self.stdin = _FakeStdin()
        self.stdout = _FakeReader(stdout)
        self.stderr = _FakeReader(stderr)
        self.returncode = None
        self.killed = False
        self.waited = False

    def kill(self):
        self.killed = True

    async def wait(self):
        self.waited = True
        self.returncode = -9 if self.killed else 0
        return self.returncode


class _MemoryArtifactRepository:
    def __init__(self):
        self.rows = {}
        self.save_count = 0

    async def get(self, fingerprint):
        return self.rows.get(fingerprint)

    async def save_detached(self, artifact):
        self.rows[artifact.fingerprint] = artifact
        self.save_count += 1


def _solidity_output():
    return {
        "contracts": {
            "C.sol": {
                "C": {
                    "storageLayout": {
                        "storage": [
                            {
                                "label": "value",
                                "slot": "0",
                                "offset": 0,
                                "type": "t_uint256",
                                "contract": "C.sol:C",
                            }
                        ],
                        "types": {
                            "t_uint256": {
                                "encoding": "inplace",
                                "label": "uint256",
                                "numberOfBytes": "32",
                            }
                        },
                    }
                }
            }
        }
    }


class CompilerArtifactTests(unittest.TestCase):
    def test_standard_input_asks_for_runtime_code_only_when_it_is_compared(self):
        layouts = ["storageLayout", "transientStorageLayout", "metadata"]
        runtime = [
            "evm.deployedBytecode.object",
            "evm.deployedBytecode.immutableReferences",
            "evm.deployedBytecode.linkReferences",
        ]
        for include_runtime, expected in ((False, layouts), (True, layouts + runtime)):
            with self.subTest(include_runtime=include_runtime):
                standard_input = LayoutParser().build_solidity_standard_input(
                    {"C.sol": "contract C { uint256 value; }"},
                    None,
                    include_runtime=include_runtime,
                )
                selection = standard_input["settings"]["outputSelection"]["*"]
                self.assertEqual(selection[""], ["ast"])
                self.assertEqual(selection["*"], expected)

    def test_fingerprint_covers_exact_compiler_input(self):
        parser = LayoutParser()
        first_input = parser.build_solidity_standard_input(
            {"C.sol": "contract C {}"}, None
        )
        second_input = parser.build_solidity_standard_input(
            {"C.sol": "contract C { uint x; }"}, None
        )
        first = parser.artifact_fingerprint(
            language="Solidity",
            compiler_version="v0.8.30+commit.73712a01",
            pipeline="solc-standard-json",
            standard_input=first_input,
        )
        repeated = parser.artifact_fingerprint(
            language="Solidity",
            compiler_version="v0.8.30+commit.73712a01",
            pipeline="solc-standard-json",
            standard_input=first_input,
        )
        changed = parser.artifact_fingerprint(
            language="Solidity",
            compiler_version="v0.8.30+commit.73712a01",
            pipeline="solc-standard-json",
            standard_input=second_input,
        )
        self.assertEqual(first, repeated)
        self.assertNotEqual(first, changed)

    def test_solidity_target_selection_is_exact_and_unambiguous(self):
        parser = LayoutParser()
        output = {
            "contracts": {
                "A.sol": {"Vault": {"storageLayout": {"storage": ["a"]}}},
                "B.sol": {
                    "Vault": {"storageLayout": {"storage": ["b"]}},
                    "VaultHelper": {"storageLayout": {"storage": ["helper"]}},
                },
            }
        }

        self.assertEqual(
            parser._extract_layout("Vault", output, "B.sol:Vault"),
            {"storage": ["b"]},
        )
        with self.assertRaisesRegex(CompilationError, "Ambiguous contract name"):
            parser._extract_layout("Vault", output)
        with self.assertRaises(Exception):
            parser._extract_layout("VaultHelp", output)


class CompilerArtifactCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_solidity_requests_compile_once_then_hit_cache(self):
        parser = LayoutParser()
        repo = _MemoryArtifactRepository()
        sources = {"C.sol": "contract C { uint256 value; }"}
        standard_input = parser.build_solidity_standard_input(sources, None)

        async def compile_once(**_kwargs):
            await asyncio.sleep(0.01)
            return _solidity_output(), standard_input

        parser._compile_with_layout = AsyncMock(side_effect=compile_once)
        calls = [
            parser.parse_with_artifact(
                "C",
                sources,
                "0.8.30",
                compiler_artifact_repo=repo,
            )
            for _ in range(3)
        ]

        results = await asyncio.gather(*calls)
        cached_layout, cached_artifact = await parser.parse_with_artifact(
            "C",
            sources,
            "0.8.30",
            compiler_artifact_repo=repo,
        )

        self.assertEqual(parser._compile_with_layout.await_count, 1)
        self.assertEqual(repo.save_count, 1)
        self.assertEqual(parser._compilations, {})
        self.assertEqual(
            [layout.to_dict() for layout, _artifact in results],
            [cached_layout.to_dict()] * 3,
        )
        self.assertTrue(
            all(
                artifact.fingerprint == cached_artifact.fingerprint
                for _layout, artifact in results
            )
        )

    async def test_invalid_cached_artifact_is_recompiled_and_replaced(self):
        parser = LayoutParser()
        repo = _MemoryArtifactRepository()
        sources = {"C.sol": "contract C { uint256 value; }"}
        standard_input = parser.build_solidity_standard_input(sources, None)
        valid = parser._make_artifact(
            language="Solidity",
            compiler_version="0.8.30",
            pipeline="solc-standard-json",
            standard_input=standard_input,
            compiler_output=_solidity_output(),
            sources=sources,
        )
        repo.rows[valid.fingerprint] = replace(valid, compiler_output={})
        parser._compile_with_layout = AsyncMock(
            return_value=(_solidity_output(), standard_input)
        )

        layout, artifact = await parser.parse_with_artifact(
            "C",
            sources,
            "0.8.30",
            compiler_artifact_repo=repo,
        )

        self.assertEqual(layout.variables[0].name, "value")
        self.assertEqual(parser._compile_with_layout.await_count, 1)
        self.assertEqual(repo.save_count, 1)
        self.assertEqual(repo.rows[artifact.fingerprint].compiler_output, _solidity_output())

    async def test_a_failed_compile_is_not_stored_and_rests_before_a_retry(self):
        parser = LayoutParser()
        repo = _MemoryArtifactRepository()
        parser._compile_with_layout = AsyncMock(
            side_effect=CompilationError("compiler failed")
        )

        async def fails():
            # Even a request that does not wait learns of the failure, so a
            # compile that cannot succeed never looks as if it were running.
            with self.assertRaisesRegex(CompilationError, "compiler failed"):
                await parser.parse_with_artifact(
                    "C",
                    {"C.sol": "contract C {}"},
                    "0.8.30",
                    compiler_artifact_repo=repo,
                    compile_wait_seconds=wait,
                )

        for wait in (None, None, 0):
            await fails()
        self.assertEqual(parser._compile_with_layout.await_count, 1)

        wait = None
        with patch("app.services.layout.FAILED_COMPILE_REST_SECONDS", 0):
            parser._failures.clear()
            await fails()
            await fails()
        self.assertEqual(parser._compile_with_layout.await_count, 3)
        self.assertEqual(repo.rows, {})
        self.assertEqual(repo.save_count, 0)
        self.assertEqual(parser._compilations, {})

    async def test_vyper_entry_source_is_part_of_cache_identity(self):
        parser = LayoutParser()
        repo = _MemoryArtifactRepository()
        sources = {
            "A.vy": "# @version 0.3.10\na: public(uint256)\n",
            "B.vy": "# @version 0.3.10\nb: public(uint256)\n",
        }

        async def compile_target(*, entry_source, **_kwargs):
            name = entry_source.removesuffix(".vy").lower()
            return (
                {name: {"type": "uint256", "slot": 0}},
                "0x5f5ffd",
            )

        parser._compile_vyper_with_layout = AsyncMock(side_effect=compile_target)
        first_layout, first_artifact = await parser.parse_vyper_with_artifact(
            "A",
            sources,
            "0.3.10",
            entry_source="A.vy",
            compiler_artifact_repo=repo,
        )
        second_layout, second_artifact = await parser.parse_vyper_with_artifact(
            "B",
            sources,
            "0.3.10",
            entry_source="B.vy",
            compiler_artifact_repo=repo,
        )
        await parser.parse_vyper_with_artifact(
            "A",
            sources,
            "0.3.10",
            entry_source="A.vy",
            compiler_artifact_repo=repo,
        )

        self.assertEqual(first_layout.variables[0].name, "a")
        self.assertEqual(second_layout.variables[0].name, "b")
        self.assertNotEqual(first_artifact.fingerprint, second_artifact.fingerprint)
        self.assertEqual(parser._compile_vyper_with_layout.await_count, 2)
        self.assertEqual(repo.save_count, 2)

    async def test_erc7201_harness_compilation_is_cached(self):
        parser = LayoutParser()
        repo = _MemoryArtifactRepository()
        sources = {"C.sol": "contract C {}"}
        harness_source = "contract SlotScanERC7201Harness { uint256 value; }"
        augmented_sources = {
            **sources,
            ERC7201_HARNESS_SOURCE: harness_source,
        }
        standard_input = parser.build_solidity_standard_input(
            augmented_sources,
            None,
            None,
        )
        compiler_output = {
            "contracts": {
                ERC7201_HARNESS_SOURCE: {
                    ERC7201_HARNESS_CONTRACT: {
                        "storageLayout": {
                            "storage": [
                                {
                                    "label": "value",
                                    "slot": "0",
                                    "offset": 0,
                                    "type": "t_uint256",
                                }
                            ],
                            "types": {
                                "t_uint256": {
                                    "encoding": "inplace",
                                    "label": "uint256",
                                    "numberOfBytes": "32",
                                }
                            },
                        }
                    }
                }
            }
        }
        parser._compile_with_layout = AsyncMock(
            return_value=(compiler_output, standard_input)
        )

        first, _ = await parser.compile_exact_namespace_types(
            sources=sources,
            compiler_version="0.8.30",
            compiler_settings=None,
            harness_source=harness_source,
            compiler_artifact_repo=repo,
        )
        second, _ = await parser.compile_exact_namespace_types(
            sources=sources,
            compiler_version="0.8.30",
            compiler_settings=None,
            harness_source=harness_source,
            compiler_artifact_repo=repo,
        )

        self.assertEqual(first, second)
        self.assertEqual(parser._compile_with_layout.await_count, 1)
        self.assertEqual(repo.save_count, 1)


class SlowCompilationTests(unittest.IsolatedAsyncioTestCase):
    """A compile that outlasts its request keeps running and is stored."""

    sources = {"C.sol": "contract C { uint256 value; }"}

    def setUp(self):
        self.repo = _MemoryArtifactRepository()
        self.finish = asyncio.Event()
        self.stopped = False

    def _parser(self, **settings):
        parser = LayoutParser(Settings(**settings))

        async def compile_slowly(*, sources, **_kwargs):
            try:
                await self.finish.wait()
            except asyncio.CancelledError:
                self.stopped = True
                raise
            return (
                _solidity_output(),
                parser.build_solidity_standard_input(sources, None),
            )

        parser._compile_with_layout = AsyncMock(side_effect=compile_slowly)
        return parser

    def _parse(self, parser, wait=None, sources=None):
        return parser.parse_with_artifact(
            "C",
            sources or self.sources,
            "0.8.30",
            compiler_artifact_repo=self.repo,
            compile_wait_seconds=wait,
        )

    async def test_a_compile_outlives_the_requests_that_gave_up_on_it(self):
        parser = self._parser()

        with self.assertRaises(CompilationPendingError):
            await self._parse(parser, wait=0.01)
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(self._parse(parser), timeout=0.01)
        self.assertFalse(self.stopped)

        waiting = asyncio.create_task(self._parse(parser))
        await asyncio.sleep(0)
        self.finish.set()
        layout, _ = await waiting
        stored, _ = await self._parse(parser, wait=0)

        self.assertEqual(layout.variables[0].name, "value")
        self.assertEqual(stored.to_dict(), layout.to_dict())
        self.assertEqual(parser._compile_with_layout.await_count, 1)
        self.assertEqual(self.repo.save_count, 1)
        self.assertEqual(parser._compilations, {})

    async def test_the_wait_counts_from_the_start_of_the_compile(self):
        parser = self._parser()
        loop = asyncio.get_running_loop()
        with self.assertRaises(CompilationPendingError):
            await self._parse(parser, wait=0.05)

        started = loop.time()
        with self.assertRaises(CompilationPendingError):
            await self._parse(parser, wait=0.05)

        self.assertLess(loop.time() - started, 0.04)
        await parser.close()

    async def test_waiters_do_not_wait_for_the_save(self):
        parser = self._parser()
        saving = asyncio.Event()

        async def save_detached(_artifact):
            await saving.wait()
            raise RuntimeError("database is locked")

        self.repo.save_detached = save_detached
        self.finish.set()

        layout, _ = await self._parse(parser)

        self.assertEqual(layout.variables[0].name, "value")
        self.assertEqual(len(parser._compilations), 1)
        saving.set()
        with self.assertLogs("app.services.layout", "WARNING"):
            await asyncio.gather(
                *(running.task for running in parser._compilations.values())
            )
        self.assertEqual(parser._compilations, {})

    async def test_pending_compiles_are_limited(self):
        parser = self._parser(MAX_PENDING_COMPILATIONS=1)
        with self.assertRaises(CompilationPendingError):
            await self._parse(parser, wait=0)

        with self.assertRaisesRegex(CompilationPendingError, "Too many"):
            await self._parse(parser, sources={"C.sol": "contract C {}"})

        self.assertEqual(len(parser._compilations), 1)
        await parser.close()

    async def test_shutdown_stops_running_compiles(self):
        parser = self._parser()
        with self.assertRaises(CompilationPendingError):
            await self._parse(parser, wait=0.01)

        await parser.close()

        self.assertTrue(self.stopped)
        self.assertEqual(parser._compilations, {})
        self.assertEqual(self.repo.rows, {})


class VyperTargetTests(unittest.IsolatedAsyncioTestCase):
    async def test_vyper_target_requires_an_exact_or_unique_entry_source(self):
        parser = LayoutParser()
        sources = {
            "A.vy": "# @version 0.3.10\n",
            "B.vy": "# @version 0.3.10\n",
        }

        with self.assertRaisesRegex(CompilationError, "Ambiguous Vyper entry source"):
            await parser.parse_vyper_with_artifact(
                "A",
                sources,
                "0.3.10",
            )
        with self.assertRaisesRegex(CompilationError, "entry source not found"):
            await parser.parse_vyper_with_artifact(
                "A",
                sources,
                "0.3.10",
                entry_source="Missing.vy",
            )

    async def test_vyper_generates_runtime_code_only_when_it_is_compared(self):
        parser = LayoutParser()
        parser._compile_vyper_with_layout = AsyncMock(
            return_value=(
                {
                    "value": {
                        "type": "uint256",
                        "slot": 0,
                    }
                },
                "0x5f5ffd",
            )
        )

        fingerprints = set()
        for include_runtime, outputs, runtime in (
            (False, ["layout"], None),
            (True, ["layout", "bytecode_runtime"], "0x5f5ffd"),
        ):
            with self.subTest(include_runtime=include_runtime):
                layout, artifact = await parser.parse_vyper_with_artifact(
                    "Vault",
                    {
                        "Vault.vy": (
                            "# @version 0.3.10\nvalue: public(uint256)\n"
                        )
                    },
                    "0.3.10",
                    entry_source="Vault.vy",
                    include_runtime=include_runtime,
                )

                self.assertEqual(layout.variables[0].name, "value")
                self.assertEqual(layout.variables[0].slot, 0)
                self.assertEqual(
                    artifact.compiler_output.get("bytecodeRuntime"), runtime
                )
                self.assertEqual(
                    artifact.standard_input["settings"]["outputSelection"], outputs
                )
                fingerprints.add(artifact.fingerprint)
        self.assertEqual(len(fingerprints), 2)

    async def test_vyper_runner_stages_complete_source_tree(self):
        parser = LayoutParser()
        layout_line = (
            json.dumps(
                {
                    "storage_layout": {
                        "balanceOf": {
                            "type": "HashMap[address, uint256]",
                            "slot": 7,
                            "n_slots": 1,
                        }
                    }
                }
            ).encode()
            + b"\n"
        )
        sources = {
            "src/Vault.vy": "from . import token\ninitializes: token\n",
            "src/token.vy": "balanceOf: HashMap[address, uint256]\n",
            "src/IERC20.vyi": "interface IERC20:\n    pass\n",
        }

        async def create_process(*args, **_kwargs):
            root = Path(args[args.index("-p") + 1])
            entry = Path(args[-1])
            self.assertEqual(entry, root / "src/Vault.vy")
            self.assertEqual(
                (root / "src/token.vy").read_text(encoding="utf-8"),
                sources["src/token.vy"],
            )
            self.assertEqual(
                (root / "src/IERC20.vyi").read_text(encoding="utf-8"),
                sources["src/IERC20.vyi"],
            )
            outputs = args[args.index("-f") + 1]
            return _FakeProcess(
                layout_line
                + (b"0x5f5ffd\n" if outputs == "layout,bytecode_runtime" else b"")
            )

        for include_runtime, expected in ((False, None), (True, "0x5f5ffd")):
            with (
                self.subTest(include_runtime=include_runtime),
                patch(
                    "app.services.layout.asyncio.create_subprocess_exec",
                    new=AsyncMock(side_effect=create_process),
                ),
            ):
                layout, runtime = await parser._run_vyper_outputs(
                    "/usr/bin/vyper",
                    sources,
                    "src/Vault.vy",
                    {},
                    include_runtime,
                )

                self.assertEqual(layout["balanceOf"]["slot"], 7)
                self.assertEqual(runtime, expected)

    async def test_vyper_compiles_with_the_verified_settings(self):
        parser = LayoutParser()
        parser._compile_vyper_with_layout = AsyncMock(
            return_value=({"a": {"type": "uint256", "slot": 0, "n_slots": 1}}, "0x")
        )
        paths = ["venv/lib", "venv", "."]
        fingerprints = set()
        for version, settings, expected in (
            ("0.4.2", None, {}),
            ("0.4.2", {"evmVersion": "default", "search_paths": ["."]}, {}),
            ("0.4.2", {"evmVersion": "shanghai"}, {"evmVersion": "shanghai"}),
            ("0.4.2", {"search_paths": paths}, {"search_paths": paths}),
            # Older compilers take a single import root.
            ("0.3.10", {"search_paths": paths}, {}),
        ):
            with self.subTest(version=version, settings=settings):
                _, artifact = await parser.parse_vyper_with_artifact(
                    "A",
                    {"A.vy": "a: uint256\n"},
                    version,
                    compiler_settings=settings,
                )
                fingerprints.add(artifact.fingerprint)
                self.assertEqual(
                    parser._compile_vyper_with_layout.await_args.kwargs[
                        "compile_settings"
                    ],
                    expected,
                )
        # The first two compile alike, so they share one stored result.
        self.assertEqual(len(fingerprints), 4)

    def test_vyper_options_stay_inside_the_verified_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "venv/lib").mkdir(parents=True)
            for settings, expected in (
                ({}, ["-p", str(root)]),
                (
                    {
                        "evmVersion": "shanghai",
                        "search_paths": ["venv/lib", "../up", "/etc", "none", "."],
                    },
                    [
                        "-p",
                        str(root / "venv/lib"),
                        "-p",
                        str(root),
                        "--evm-version",
                        "shanghai",
                    ],
                ),
            ):
                with self.subTest(settings=settings):
                    self.assertEqual(
                        LayoutParser._vyper_options(root, settings), expected
                    )

    async def test_vyper_runner_rejects_source_path_escape(self):
        parser = LayoutParser()

        with self.assertRaisesRegex(CompilationError, "Invalid Vyper source path"):
            await parser._run_vyper_outputs(
                "/usr/bin/vyper",
                {"../Vault.vy": "value: uint256\n"},
                "../Vault.vy",
                {},
                False,
            )

    async def test_vyper_04_compiler_layout_is_not_replaced_by_source_inference(self):
        parser = LayoutParser()
        parser._compile_vyper_with_layout = AsyncMock(
            return_value=(
                {
                    "allowance": {
                        "type": "HashMap[address, HashMap[address, uint256]]",
                        "slot": 12,
                        "n_slots": 1,
                    },
                    "totalSupply": {
                        "type": "uint256",
                        "slot": 14,
                        "n_slots": 1,
                    },
                },
                "0x5f5ffd",
            )
        )

        layout, _ = await parser.parse_vyper_with_artifact(
            "Vault",
            {
                "src/Vault.vy": (
                    "# pragma version 0.4.3\n"
                    "allowance: reentrant(HashMap[address, HashMap[address, uint256]])\n"
                    "totalSupply: reentrant(uint256)\n"
                ),
                "src/token.vy": "moduleValue: uint256\n",
            },
            "vyper:0.4.3",
            entry_source="src/Vault.vy",
        )

        self.assertEqual(
            [(variable.name, variable.slot) for variable in layout.variables],
            [("allowance", 12), ("totalSupply", 14)],
        )
        allowance = layout.get_type(layout.variables[0].type_id)
        self.assertEqual(allowance.key_type, "address")
        self.assertEqual(
            allowance.value_type,
            "HashMap[address, uint256]",
        )


class CompilerPolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_request_time_install_is_disabled_by_default(self):
        parser = LayoutParser(Settings(ALLOW_COMPILER_INSTALL=False))
        with patch("app.services.layout.solcx.get_installed_solc_versions", return_value=[]):
            with self.assertRaisesRegex(CompilationError, "installation is disabled"):
                await parser._ensure_solc_version("0.8.30")

    async def test_compiler_output_limit_kills_and_reaps_process(self):
        cases = (
            (
                "stdout",
                b"{" + b"x" * 8,
                b"",
                {"MAX_COMPILER_STDOUT_BYTES": 8},
            ),
            (
                "stderr",
                b'{"contracts":{}}',
                b"x" * 9,
                {"MAX_COMPILER_STDERR_BYTES": 8},
            ),
        )
        for stream, stdout, stderr, settings in cases:
            with self.subTest(stream=stream):
                process = _FakeProcess(stdout, stderr)
                parser = LayoutParser(Settings(**settings))
                with (
                    patch(
                        "app.services.layout.get_executable",
                        return_value="/usr/bin/solc",
                    ),
                    patch(
                        "app.services.layout.asyncio.create_subprocess_exec",
                        new=AsyncMock(return_value=process),
                    ),
                ):
                    with self.assertRaisesRegex(
                        CompilationError,
                        f"{stream} exceeded 8 bytes",
                    ):
                        await parser._run_solc_standard_json(
                            "0.8.30",
                            {"language": "Solidity"},
                        )

                self.assertTrue(process.killed)
                self.assertTrue(process.waited)

    async def test_compiler_output_succeeds_exactly_at_the_limit(self):
        stdout = b'{"contracts":{}}'
        process = _FakeProcess(stdout)
        parser = LayoutParser(
            Settings(
                MAX_COMPILER_STDOUT_BYTES=len(stdout),
                MAX_COMPILER_STDERR_BYTES=0,
            )
        )
        with (
            patch(
                "app.services.layout.get_executable",
                return_value="/usr/bin/solc",
            ),
            patch(
                "app.services.layout.asyncio.create_subprocess_exec",
                new=AsyncMock(return_value=process),
            ),
        ):
            output = await parser._run_solc_standard_json(
                "0.8.30",
                {"language": "Solidity"},
            )

        self.assertEqual(output, {"contracts": {}})
        self.assertFalse(process.killed)
        self.assertTrue(process.waited)


if __name__ == "__main__":
    unittest.main()
