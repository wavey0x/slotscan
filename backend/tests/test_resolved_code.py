"""The in-memory cache of what verified code resolves to."""

import unittest

from app.models.domain import VerificationResult
from app.services.resolved_code import (
    _ENTRY_OVERHEAD_BYTES,
    ResolvedCode,
    ResolvedCodeCache,
    code_identity,
)


def _code(name: str, size: int) -> ResolvedCode:
    return ResolvedCode(
        verification=VerificationResult(
            source="sourcify",
            match_type="full",
            name=name,
            sources={f"{name}.sol": "x" * size},
        ),
        is_verified=True,
    )


class ResolvedCodeCacheTests(unittest.TestCase):
    def test_the_least_recently_used_source_makes_room(self):
        entry = _ENTRY_OVERHEAD_BYTES + 1000
        cache = ResolvedCodeCache(max_bytes=2 * entry)
        a, b, c = (code_identity(1, f"0x{n}", "0xaa") for n in "abc")
        cache.put(a, _code("A", 1000))
        cache.put(b, _code("B", 1000))
        self.assertEqual(cache.get(a).verification.name, "A")

        cache.put(c, _code("C", 1000))

        self.assertIsNone(cache.get(b))
        self.assertEqual(cache.get(a).verification.name, "A")
        self.assertEqual(cache.get(c).verification.name, "C")
        self.assertEqual(cache.size_bytes, 2 * entry)

    def test_replacing_and_oversized_entries_keep_the_count_right(self):
        cache = ResolvedCodeCache(max_bytes=_ENTRY_OVERHEAD_BYTES + 1000)
        key = code_identity(1, "0xA", "0xBB")
        cache.put(key, _code("Old", 1000))
        cache.put(code_identity(1, "0xa", "0xbb"), _code("New", 10))
        self.assertEqual(cache.get(key).verification.name, "New")
        self.assertEqual(cache.size_bytes, _ENTRY_OVERHEAD_BYTES + 10)

        cache.put(key, _code("Huge", 2000))

        self.assertIsNone(cache.get(key))
        self.assertEqual(cache.size_bytes, 0)

    def test_a_disproven_twin_is_remembered_as_such(self):
        cache = ResolvedCodeCache(max_bytes=2**20)
        twin = code_identity(1, "0xa", "0xbb")
        self.assertFalse(cache.has_proof(twin))
        cache.put_proof(twin, None)
        self.assertTrue(cache.has_proof(twin))
        self.assertIsNone(cache.get_proof(twin))
        self.assertIsNone(cache.get(twin))


if __name__ == "__main__":
    unittest.main()
