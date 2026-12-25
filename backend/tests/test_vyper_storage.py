"""Vyper storage locations, checked against bytecode and compiler output."""

import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

from web3 import Web3

from app.services.compiled_layout import compile_layout
from app.services.decoder import TypeDecoder
from app.services.layout import LayoutParser
from app.services.namespace_storage import NamespaceStorageParser
from app.services.storage_query import StorageQueryError
from app.services.storage_rules import _FIXTURE_BACKED_VYPER_VERSIONS
from app.services.tracer.preimage_index import PreimageIndex
from app.services.tracer.slot_resolver import SlotResolver
from app.utils.vyper import parse_vyper_version
from tests.test_storage_query import _service

# Reads were recorded by overriding one slot and calling the public getter, on
# deployed contracts where ``address`` is set and on compiled samples elsewhere.
# ``layout`` is that compiler's own layout output. ``values`` hold every word one
# getter call read, in a trace, and what the getter returned.
ADDRESS = "0x" + "11" * 20
READS = Path(__file__).parent / "fixtures" / "vyper_storage_reads.json"


def _infer(source, version="0.3.10"):
    return NamespaceStorageParser().parse_vyper_storage({"P.vy": source}, "P", version)


def _slots(layout):
    return {variable.name: variable.slot for variable in layout.variables}


class VyperBytecodeTests(unittest.IsolatedAsyncioTestCase):
    cases = json.loads(READS.read_text())

    def _assert_reads(self, layout, case):
        for read in case["reads"]:
            preimages = [bytes.fromhex(item[2:]) for item in read["preimages"]]
            resolver = SlotResolver(
                layout,
                PreimageIndex(
                    {
                        int.from_bytes(Web3.keccak(item), "big"): item
                        for item in preimages
                    }
                ),
            )
            with self.subTest(version=case["version"], path=read["path"]):
                word = resolver.resolve(int(read["slot"], 16))
                self.assertIsNotNone(word)
                self.assertEqual(word.path, read["path"])

    def test_every_supported_version_has_recorded_reads(self):
        recorded = {
            parse_vyper_version(case["version"]) for case in self.cases if case["reads"]
        }
        self.assertLessEqual(_FIXTURE_BACKED_VYPER_VERSIONS, recorded)

    def test_source_layout_matches_the_slots_getters_read(self):
        for case in self.cases:
            if "layout" not in case:
                self._assert_reads(_infer(case["source"], case["version"]), case)

    async def test_compiled_layout_matches_the_slots_getters_read(self):
        # Vyper 0.3.2 reserves one slot too few for a dynamic array, so only the
        # compiler knows where the variables after it are.
        for case in self.cases:
            if "layout" not in case:
                continue
            parser = LayoutParser()
            with patch.object(
                parser,
                "_compile_vyper_with_layout",
                AsyncMock(return_value=(case["layout"], "0x")),
            ):
                layout = await parser.parse_vyper(
                    "P", {"P.vy": case["source"]}, case["version"]
                )
            self._assert_reads(layout, case)
            compile_layout(layout)


class VyperValueTests(unittest.IsolatedAsyncioTestCase):
    """Contract pages and lookups show what the contract's own getters return."""

    async def _layout(self, case):
        if "layout" not in case:
            return compile_layout(_infer(case["source"], case["version"]))
        parser = LayoutParser()
        with patch.object(
            parser,
            "_compile_vyper_with_layout",
            AsyncMock(return_value=(case["layout"], "0x")),
        ):
            return compile_layout(
                await parser.parse_vyper("P", {"P.vy": case["source"]}, case["version"])
            )

    async def _read(self, layout, name, steps, words):
        service, attempt = _service(layout, words)
        service.prepare = service.prepare_exact
        declaration = next(item for item in layout.variables if item.name == name)
        if steps:
            result = await service.query(
                chain_id=1,
                address=ADDRESS,
                block_number=123,
                block_hash=attempt.block_ref.hash,
                layout_id=layout.layout_id,
                declaration_id=declaration.declaration_id,
                steps=steps,
            )
            return result["items"]
        view = await service.get_view(1, ADDRESS, 123)
        return [
            item
            for item in view["values"]["items"]
            if item["declaration_id"] == declaration.declaration_id
        ]

    async def test_text_and_structs_match_the_getters(self):
        text_versions = set()
        for case in VyperBytecodeTests.cases:
            if "values" not in case:
                continue
            layout = await self._layout(case)
            for value in case["values"]:
                with self.subTest(version=case["version"], name=value["name"]):
                    items = await self._read(
                        layout,
                        value["name"],
                        value["steps"],
                        {
                            int(slot, 16): int(word, 16)
                            for slot, word in value["words"].items()
                        },
                    )
                    self.assertEqual(
                        [
                            item["value_decoded"].lower()
                            if str(item["value_decoded"]).startswith("0x")
                            else item["value_decoded"]
                            for item in items
                        ],
                        value["value"],
                    )
                    if any(item["storage"] for item in items):
                        text_versions.add(parse_vyper_version(case["version"]))
        # No public text variable was found on a deployed 0.2.7 contract.
        self.assertEqual(
            _FIXTURE_BACKED_VYPER_VERSIONS - text_versions, {(0, 2, 7)}
        )

    async def test_an_empty_string_has_no_data_words(self):
        layout = compile_layout(_infer("name: String[64]\n"))
        [item] = await self._read(layout, "name", [], {})
        self.assertEqual(item["value_decoded"], "")
        self.assertEqual(
            item["storage"],
            {"regions": [{"role": "length", "slot": "0x0", "slot_count": "1"}]},
        )

    async def test_a_length_past_the_declared_bound_is_not_text(self):
        layout = compile_layout(
            _infer("name: String[64]\nnames: HashMap[uint256, String[64]]\n")
        )
        [item] = await self._read(layout, "name", [], {0: 65, 1: 2**255})
        self.assertIsNone(item["value_decoded"])
        self.assertEqual(int(item["value_encoded"], 16), 65)

        slot = int.from_bytes(
            Web3.keccak((3).to_bytes(32, "big") + (9).to_bytes(32, "big")), "big"
        )
        with self.assertRaises(StorageQueryError) as raised:
            await self._read(
                layout, "names", [{"kind": "mapping_key", "value": "9"}], {slot: 65}
            )
        self.assertEqual(raised.exception.code, "MALFORMED_STORAGE")

    async def test_old_nested_arrays_hash_once_per_level(self):
        # Vyper before 0.2.13 compiles ``grid[1][2]`` to hash(hash(slot) + 1) + 2.
        layout = compile_layout(_infer("pad: uint256\ngrid: uint256[3][2]\n", "0.2.8"))

        def hashed(slot):
            return int.from_bytes(Web3.keccak(slot.to_bytes(32, "big")), "big")

        steps = [{"kind": "array_index", "value": index} for index in ("1", "2")]
        [item] = await self._read(
            layout, "grid", steps, {hashed(hashed(1) + 1) + 2: 42}
        )
        self.assertEqual(item["value_decoded"], "42")


class VyperSourceTests(unittest.TestCase):
    def test_public_constants_immutables_and_events_take_no_storage(self):
        layout = _infer(
            "Transfer: event({_from: indexed(address)})\n"
            "decimals: public(constant(uint8)) = 18\n"
            "salt: public(immutable(bytes32))\n"
            "total: public(uint256)\n"
        )
        self.assertEqual(_slots(layout), {"total": 0})

    def test_allocation_is_rounded_until_vyper_038(self):
        source = "loans: address[2**64 - 1]\ncount: uint256\n"
        self.assertEqual(_slots(_infer(source, "0.3.7"))["count"], 2**64)
        self.assertEqual(_slots(_infer(source, "0.3.8"))["count"], 2**64 - 1)

    def test_array_lengths_evaluate_constant_expressions(self):
        layout = _infer(
            "MAX_TICKS: constant(int256) = 50\n"
            "ticks: uint256[MAX_TICKS/2 + 1]\n"
            "tail: uint256\n",
            "0.3.7",
        )
        self.assertEqual(_slots(layout), {"ticks": 0, "tail": 26})


    def test_decimals_decode_without_losing_digits(self):
        layout = _infer("rate: decimal\n")
        decoder = TypeDecoder()
        for scaled, expected in (
            (15_000_000_000, "1.5000000000"),
            (-1, "-0.0000000001"),
            (2**167 - 1, "18707220957835557353007165858768422651595.9365500927"),
        ):
            with self.subTest(scaled=scaled):
                word = (scaled % 2**256).to_bytes(32, "big")
                decoded = decoder.decode_word(SlotResolver(layout).resolve(0), word)
                self.assertEqual(decoded.decoded, expected)


class VyperCompilerLayoutTests(unittest.TestCase):
    main = (
        "import lib\n"
        "initializes: lib\n"
        "struct Trade:\n"
        "    who: address\n"
        "    amounts: uint256[3]\n"
        "    tag: bytes4\n"
        "trade: public(Trade)\n"
    )
    lib = "struct Point:\n    x: uint256\n    y: uint256\nowner: address\n"

    def _normalize(self, raw, sources=None, version="0.4.0"):
        return LayoutParser()._normalize_vyper_layout(
            raw,
            "main",
            sources=sources or {"main.vy": self.main, "lib.vy": self.lib},
            compiler_version=version,
        )

    def test_module_variables_are_named_by_path(self):
        layout = self._normalize(
            {
                "lib": {
                    "owner": {"type": "address", "n_slots": 1, "slot": 0},
                    "points": {
                        "type": "DynArray[Point, 2]",
                        "n_slots": 5,
                        "slot": 1,
                    },
                },
                "total": {"type": "uint256", "n_slots": 1, "slot": 6},
            }
        )
        self.assertEqual(
            _slots(layout), {"lib.owner": 0, "lib.points": 1, "total": 6}
        )
        self.assertEqual(SlotResolver(layout).resolve(5).path, "lib.points[1].y")
        compile_layout(layout)

    def test_struct_members_come_from_the_source(self):
        layout = self._normalize(
            {"trade": {"type": "Trade", "n_slots": 5, "slot": 0}}
        )
        resolver = SlotResolver(layout)
        self.assertEqual(
            [resolver.resolve(slot).path for slot in range(5)],
            [
                "trade.who",
                "trade.amounts[0]",
                "trade.amounts[1]",
                "trade.amounts[2]",
                "trade.tag",
            ],
        )

    def test_a_type_the_compiler_sizes_differently_is_not_decoded(self):
        conflicting = {
            "main.vy": self.main,
            "other.vy": "struct Trade:\n    id: uint256\n",
        }
        for sources, slots in ((None, 9), (conflicting, 5), ({"a.vy": ""}, 5)):
            with self.subTest(slots=slots, sources=sources):
                layout = self._normalize(
                    {
                        "trade": {"type": "Trade", "n_slots": slots, "slot": 0},
                        "tail": {"type": "uint256", "n_slots": 1, "slot": slots},
                    },
                    sources=sources,
                )
                resolver = SlotResolver(layout)
                for slot in (0, slots - 1):
                    word = resolver.resolve(slot)
                    self.assertEqual((word.kind, word.path), ("opaque", "trade"))
                    self.assertEqual(word.fields, ())
                self.assertEqual(resolver.resolve(slots).path, "tail")
                compile_layout(layout)

    def test_flags_are_words_even_when_printed_with_members(self):
        layout = self._normalize(
            {
                "roles": {
                    "type": "HashMap[address, flag Role('ADMIN','MINTER')]",
                    "n_slots": 1,
                    "slot": 0,
                }
            },
            sources={"main.vy": "flag Role:\n    ADMIN\n    MINTER\n"},
        )
        self.assertEqual(layout.variables[0].label, "HashMap[address, Role]")
        roles = layout.get_type(layout.variables[0].type_id)
        self.assertEqual(roles.value_type, "Role")
        self.assertEqual(layout.get_type("Role").num_bytes, 32)

    def test_imported_interfaces_are_named_without_their_file(self):
        sources = {"main.vy": "from lib import IThing\n", "lib/IThing.vyi": ""}
        for printed in (
            "/tmp/tmpk32a/lib/IThing.vyi",
            "interface lib/IThing.vyi",
            "IThing.vyi",
        ):
            with self.subTest(printed=printed):
                layout = self._normalize(
                    {
                        "one": {"type": printed, "n_slots": 1, "slot": 0},
                        "many": {
                            "type": f"HashMap[address, DynArray[{printed}, 3]]",
                            "n_slots": 1,
                            "slot": 1,
                        },
                    },
                    sources=sources,
                )
                expected = ["IThing", "HashMap[address, DynArray[IThing, 3]]"]
                for field in ("type_id", "label"):
                    self.assertEqual(
                        [getattr(item, field) for item in layout.variables],
                        expected,
                    )


if __name__ == "__main__":
    unittest.main()
