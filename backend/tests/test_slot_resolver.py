"""Slot resolution across nested, packed, and dynamic storage."""

import unittest

from eth_abi import encode
from web3 import Web3

from app.api.slot_responses import group_changes_by_slot
from app.config import Settings
from app.services.decoder import TypeDecoder
from app.services.layout import LayoutParser
from app.services.tracer.evidence import StepValues, prove_word
from app.services.tracer.preimage_index import PreimageIndex
from app.services.tracer.slot_resolver import SlotResolver
from app.services.tracer.tracer import TransactionAnalysisService

ACCOUNT = "0x" + "11" * 20


def value(label, size):
    return {"encoding": "inplace", "label": label, "numberOfBytes": str(size)}


def member(label, slot, offset, type_id):
    return {"label": label, "slot": str(slot), "offset": offset, "type": type_id}


def word(value):
    return f"0x{value:064x}"


# struct Info { uint128 gross; int128 net; uint64 at; bool live; Fee fee;
#               uint16[4] rates; uint256[] log; string note; }
# struct Fee { address to; uint96 bps; }
RAW_LAYOUT = {
    "storage": [
        member("paused", 0, 0, "t_bool"),
        member("owner", 0, 1, "t_address"),
        member("infos", 1, 0, "t_mapping"),
        member("info", 2, 0, "t_struct_info"),
        member("tail", 8, 0, "t_uint256"),
    ],
    "types": {
        "t_bool": value("bool", 1),
        "t_address": value("address", 20),
        "t_uint16": value("uint16", 2),
        "t_uint64": value("uint64", 8),
        "t_uint96": value("uint96", 12),
        "t_uint128": value("uint128", 16),
        "t_int128": value("int128", 16),
        "t_uint256": value("uint256", 32),
        "t_string_storage": {
            "encoding": "bytes",
            "label": "string",
            "numberOfBytes": "32",
        },
        "t_array(t_uint16)4_storage": {
            **value("uint16[4]", 32),
            "base": "t_uint16",
        },
        "t_array(t_uint256)dyn_storage": {
            "encoding": "dynamic_array",
            "label": "uint256[]",
            "numberOfBytes": "32",
            "base": "t_uint256",
        },
        "t_struct_fee": {
            **value("struct Fee", 32),
            "members": [
                member("to", 0, 0, "t_address"),
                member("bps", 0, 20, "t_uint96"),
            ],
        },
        "t_struct_info": {
            **value("struct Info", 192),
            "members": [
                member("gross", 0, 0, "t_uint128"),
                member("net", 0, 16, "t_int128"),
                member("at", 1, 0, "t_uint64"),
                member("live", 1, 8, "t_bool"),
                member("fee", 2, 0, "t_struct_fee"),
                member("rates", 3, 0, "t_array(t_uint16)4_storage"),
                member("log", 4, 0, "t_array(t_uint256)dyn_storage"),
                member("note", 5, 0, "t_string_storage"),
            ],
        },
        "t_mapping": {
            "encoding": "mapping",
            "label": "mapping(address => struct Info)",
            "numberOfBytes": "32",
            "key": "t_address",
            "value": "t_struct_info",
        },
    },
}


class SlotResolverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.layout = LayoutParser().parse_from_raw_layout("Nested", RAW_LAYOUT)
        preimage = encode(["address", "uint256"], [ACCOUNT, 1])
        cls.entry = int.from_bytes(Web3.keccak(preimage), "big")
        cls.preimages = PreimageIndex({cls.entry: preimage})

    def resolve(self, slot):
        return SlotResolver(self.layout, self.preimages).resolve(slot)

    def test_every_struct_word_resolves_the_same_way_wherever_it_lives(self):
        for base, root in ((2, "info"), (self.entry, f"infos[{ACCOUNT}]")):
            expected = [
                (f"{root}.gross", f"{root}.net"),
                (f"{root}.at", f"{root}.live"),
                (f"{root}.fee.to", f"{root}.fee.bps"),
                tuple(f"{root}.rates[{index}]" for index in range(4)),
                (f"{root}.log (array length)",),
                (f"{root}.note",),
            ]
            with self.subTest(root=root):
                self.assertEqual(
                    [self.resolve(base + offset).paths for offset in range(6)],
                    expected,
                )

    def test_data_of_dynamic_members_resolves_through_folded_hashes(self):
        # solc hashes these fixed slots at compile time, so no SHA3 is traced.
        log = int.from_bytes(Web3.keccak((6).to_bytes(32, "big")), "big")
        note = int.from_bytes(Web3.keccak((7).to_bytes(32, "big")), "big")

        element = self.resolve(log + 2)
        self.assertEqual((element.path, element.length_slot), ("info.log[2]", 6))
        data = self.resolve(note + 1)
        self.assertEqual((data.path, data.data_index), ("info.note", 1))

    def test_slots_without_a_declaration_or_preimage_stay_unresolved(self):
        for slot in (9, self.entry + 6, self.entry - 1, 2**200):
            with self.subTest(slot=slot):
                self.assertIsNone(self.resolve(slot))

    def test_mapping_preimages_of_the_other_language_are_ignored(self):
        # Vyper hashes slot ++ key. Solidity must not read that as a mapping.
        preimage = encode(["uint256", "address"], [1, ACCOUNT])
        slot = int.from_bytes(Web3.keccak(preimage), "big")
        resolver = SlotResolver(self.layout, PreimageIndex({slot: preimage}))

        self.assertIsNone(resolver.resolve(slot))

    def test_cyclic_preimages_do_not_recurse_forever(self):
        first, second = 2**200, 2**210
        preimages = PreimageIndex(
            {
                first: second.to_bytes(32, "big"),
                second: first.to_bytes(32, "big"),
            }
        )

        self.assertIsNone(SlotResolver(self.layout, preimages).resolve(first))

    def test_packed_words_name_and_decode_every_member(self):
        tracer = TransactionAnalysisService(object(), Settings(), TypeDecoder())
        packed = ((2**128 - 5) << 128) | 7
        changes = tracer._decode_changes(
            [
                (word(self.entry), word(0), word(packed), 1, 1),
                (word(0), word(0), word(int(ACCOUNT, 16) << 8 | 1), 2, 2),
            ],
            self.layout,
            self.preimages,
        )
        struct_slot, declared_slot = group_changes_by_slot(changes, ACCOUNT)

        self.assertEqual(struct_slot.variable_path, f"infos[{ACCOUNT}]")
        self.assertEqual(struct_slot.struct_definition.name, "Info")
        self.assertIsNone(struct_slot.struct_field)
        self.assertEqual(
            [
                (field.name, field.type_label, field.after.value_decoded)
                for field in struct_slot.packed_fields
            ],
            [("gross", "uint128", 7), ("net", "int128", -5)],
        )
        # Separate top-level variables share a word but have no container.
        self.assertIsNone(declared_slot.variable_path)
        self.assertEqual(declared_slot.resolved_paths, ["paused", "owner"])
        self.assertEqual(
            [
                (field.name, field.after.value_decoded)
                for field in declared_slot.packed_fields
            ],
            [("paused", True), ("owner", ACCOUNT)],
        )


class StepEvidenceTests(unittest.TestCase):
    def test_values_are_read_as_of_one_step(self):
        values = StepValues({5: (1, ((10, 2), (20, 3))), 6: (None, ((10, 4),))})

        self.assertEqual([values.before(5, step) for step in (10, 11, 21)], [1, 2, 3])
        self.assertIsNone(values.before(6, 10))
        self.assertIsNone(values.before(7, 10))
        self.assertEqual(values.next_after(5, 10), 3)
        self.assertIsNone(values.next_after(5, 20))

    def test_array_elements_need_a_length_that_covers_them(self):
        layout = LayoutParser().parse_from_raw_layout("Nested", RAW_LAYOUT)
        root = int.from_bytes(Web3.keccak((6).to_bytes(32, "big")), "big")
        element = SlotResolver(layout).resolve(root + 1)

        def proven(values):
            return prove_word(
                element,
                old_value=word(0),
                new_value=word(1),
                step=10,
                values=StepValues(values),
            )

        self.assertIsNone(proven({}))
        self.assertIsNone(proven({6: (1, ())}))
        self.assertIs(proven({6: (1, ((9, 2),))}), element)
        self.assertIsNone(proven({6: (1, ((11, 2),))}))


class HeuristicDecodingTests(unittest.TestCase):
    def test_unknown_amounts_do_not_pose_as_addresses(self):
        decoder = TypeDecoder()

        def decoded(number):
            return decoder.decode_word(None, number.to_bytes(32, "big")).type_label

        self.assertEqual(decoded(10**18), "uint256")
        self.assertEqual(decoded(10**30), "uint256")
        self.assertEqual(decoded(2**160), "uint256")
        self.assertEqual(decoded(int(ACCOUNT, 16)), "address")
        self.assertEqual(decoded(0x00000000006C3852CBEF3E08E8DF289169EDE581), "address")


if __name__ == "__main__":
    unittest.main()
