import asyncio
import re
import unittest

from web3.exceptions import (
    BlockNotFound,
    ContractLogicError,
    Web3RPCError,
)

from app.config import Settings
from app.models.errors import (
    ExecutionFailedError,
    InvalidBlockError,
    RPCError,
    UnsupportedChainError,
)
from app.services.web3_provider import (
    BlockRef,
    SharedCodeReader,
    StorageAttempt,
    Web3Provider,
)


BLOCK_HASH = "0x" + "ab" * 32
ADDRESS = "0x" + "11" * 20


async def _read_headers(reader):
    try:
        return await reader.readuntil(b"\r\n\r\n")
    except asyncio.IncompleteReadError:
        return b""


class _FakeProvider:
    def __init__(self):
        self.calls = []
        self.response_override = None

    async def make_request(self, method, params):
        self.calls.append((method, params))
        if self.response_override is not None:
            return self.response_override
        address, slot_words = next(iter(params[0].items()))
        return {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                address.lower(): [
                    f"0x{int(slot, 16):064x}" for slot in slot_words
                ]
            },
        }


class _FakeEth:
    def __init__(self):
        self.identifiers = []
        self.block = {"number": 123, "hash": bytes.fromhex(BLOCK_HASH[2:])}

    async def get_block(self, selector):
        return self.block

    async def get_code(self, address, block_identifier):
        self.identifiers.append(("code", block_identifier))
        return b"\x60\x00"

    async def call(self, transaction, block_identifier):
        self.identifiers.append(("call", block_identifier))
        return bytes(32)


class _FakeWeb3:
    def __init__(self):
        self.eth = _FakeEth()
        self.provider = _FakeProvider()


class StorageAttemptTests(unittest.IsolatedAsyncioTestCase):
    def make_attempt(self, web3=None):
        return StorageAttempt(
            web3=web3 or _FakeWeb3(),
            block_ref=BlockRef(1, 123, BLOCK_HASH),
            timeout_seconds=2,
        )

    async def test_native_read_deduplicates_and_preserves_slot_order(self):
        attempt = self.make_attempt()

        values = await attempt.get_storage_values(
            1,
            ADDRESS,
            [2, 1, 2],
            123,
        )

        self.assertEqual(values, {2: f"0x{2:064x}", 1: f"0x{1:064x}"})
        method, params = attempt.web3.provider.calls[0]
        self.assertEqual(method, "eth_getStorageValues")
        self.assertEqual(
            list(next(iter(params[0].values()))),
            [f"0x{2:064x}", f"0x{1:064x}"],
        )
        self.assertEqual(
            params[1],
            {"blockHash": BLOCK_HASH, "requireCanonical": True},
        )

    async def test_empty_read_performs_no_rpc(self):
        web3 = _FakeWeb3()

        values = await self.make_attempt(web3).get_storage_values(
            1,
            ADDRESS,
            [],
            123,
        )

        self.assertEqual(values, {})
        self.assertEqual(web3.provider.calls, [])

    async def test_native_read_chunks_at_reth_limit_with_same_block(self):
        web3 = _FakeWeb3()
        slots = list(range(1025))

        values = await self.make_attempt(web3).get_storage_values(
            1,
            ADDRESS,
            slots,
            123,
        )

        self.assertEqual(len(values), 1025)
        self.assertEqual(
            [len(next(iter(params[0].values()))) for _, params in web3.provider.calls],
            [1024, 1],
        )
        self.assertEqual(
            {str(params[1]) for _, params in web3.provider.calls},
            {str({"blockHash": BLOCK_HASH, "requireCanonical": True})},
        )

    async def test_general_provider_encodes_integer_block_as_hex(self):
        provider = Web3Provider(Settings())
        web3 = _FakeWeb3()
        provider._instances[1] = web3

        values = await provider.get_storage_values(1, ADDRESS, [0], 123)

        self.assertEqual(values, {0: "0x" + "00" * 32})
        self.assertEqual(web3.provider.calls[0][1][1], "0x7b")

    async def test_general_provider_preserves_eip1898_object(self):
        provider = Web3Provider(Settings())
        web3 = _FakeWeb3()
        provider._instances[1] = web3
        block = {"blockNumber": "0x7b"}

        await provider.get_storage_values(1, ADDRESS, [0], block)

        self.assertIs(web3.provider.calls[0][1][1], block)

    async def test_general_provider_forwards_allowed_tags_unchanged(self):
        provider = Web3Provider(Settings())
        web3 = _FakeWeb3()
        provider._instances[1] = web3

        for tag in ("earliest", "finalized", "latest", "pending", "safe"):
            await provider.get_storage_values(1, ADDRESS, [0], tag)

        self.assertEqual(
            [params[1] for _, params in web3.provider.calls],
            ["earliest", "finalized", "latest", "pending", "safe"],
        )

    async def test_general_provider_rejects_stringified_numbers_and_tags(self):
        provider = Web3Provider(Settings())
        for block in ("123", "0x7b", "LATEST"):
            with self.subTest(block=block):
                web3 = _FakeWeb3()
                provider._instances[1] = web3
                with self.assertRaises(RPCError):
                    await provider.get_storage_values(1, ADDRESS, [0], block)
                self.assertEqual(web3.provider.calls, [])

    async def test_every_other_state_call_uses_exact_eip1898_identifier(self):
        web3 = _FakeWeb3()
        attempt = self.make_attempt(web3)

        await attempt.get_code(1, ADDRESS, 123)
        await attempt.eth_call(1, {"to": ADDRESS}, 123)

        expected = {"blockHash": BLOCK_HASH, "requireCanonical": True}
        self.assertEqual(
            web3.eth.identifiers,
            [("code", expected), ("call", expected)],
        )

    async def test_rejects_invalid_slots_before_rpc(self):
        for slot in (-1, 2**256, True, "1"):
            with self.subTest(slot=slot):
                web3 = _FakeWeb3()
                with self.assertRaises(ValueError):
                    await self.make_attempt(web3).get_storage_values(
                        1,
                        ADDRESS,
                        [slot],
                        123,
                    )
                self.assertEqual(web3.provider.calls, [])

    async def test_rejects_rpc_errors_and_malformed_results(self):
        cases = (
            {"error": {"code": -32602, "message": "private endpoint detail"}},
            {"result": []},
            {"result": {}},
            {"result": {ADDRESS: [], "0x" + "22" * 20: []}},
            {"result": {ADDRESS: []}},
            {"result": {ADDRESS: ["0x01"]}},
            {"result": {ADDRESS: ["0x" + "gg" * 32]}},
        )
        for response in cases:
            with self.subTest(response=response):
                web3 = _FakeWeb3()
                web3.provider.response_override = response
                with self.assertRaises(RPCError):
                    await self.make_attempt(web3).get_storage_values(
                        1,
                        ADDRESS,
                        [0],
                        123,
                    )

    async def test_exact_number_hash_pair_is_validated(self):
        provider = Web3Provider(Settings())
        web3 = _FakeWeb3()
        provider._instances[1] = web3

        attempt = await provider.create_exact_storage_attempt(1, 123, BLOCK_HASH)

        self.assertIs(attempt.web3, web3)
        with self.assertRaisesRegex(InvalidBlockError, "same block"):
            await provider.create_exact_storage_attempt(
                1,
                123,
                "0x" + "cd" * 32,
            )

    async def test_failures_are_typed_and_never_quote_the_endpoint(self):
        secret = "https://rpc.example/v1/secret-key"
        cases = (
            (ConnectionError(f"Cannot connect to {secret}"), RPCError),
            (Web3RPCError(f"rate limited at {secret}"), RPCError),
            (ContractLogicError("execution reverted"), ExecutionFailedError),
            (Web3RPCError("EVM error: InvalidFEOpcode"), ExecutionFailedError),
        )
        for failure, expected in cases:
            with self.subTest(failure=failure):

                async def call(*_args, **_kwargs):
                    raise failure

                web3 = _FakeWeb3()
                web3.eth.call = call
                provider = Web3Provider(Settings())
                provider._instances[1] = web3
                for reader in (provider, self.make_attempt(web3)):
                    with self.assertRaises(expected) as raised:
                        await reader.eth_call(1, {"to": ADDRESS}, 123)
                    self.assertNotIn("secret-key", str(raised.exception))

    async def test_requests_share_one_keep_alive_connection(self):
        connections = 0
        body = b'{"jsonrpc":"2.0","id":0,"result":"0x7b"}'

        async def serve(reader, writer):
            nonlocal connections
            connections += 1
            while headers := await _read_headers(reader):
                length = re.search(rb"content-length: (\d+)", headers.lower())
                await reader.readexactly(int(length[1]))
                writer.write(
                    b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n"
                    b"content-length: %d\r\n\r\n%s" % (len(body), body)
                )
                await writer.drain()
            writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        provider = Web3Provider(Settings(RPC_URL_1=f"http://127.0.0.1:{port}"))
        try:
            for _ in range(3):
                self.assertEqual(await provider.get_block_number(1), 123)
        finally:
            await provider.close()
            server.close()
        self.assertEqual(connections, 1)

    async def test_missing_blocks_and_chains_are_client_errors(self):
        async def missing(_selector):
            raise BlockNotFound("Block with id: '0x1' not found.")

        web3 = _FakeWeb3()
        web3.eth.get_block = missing
        provider = Web3Provider(Settings())
        with self.assertRaises(UnsupportedChainError):
            await provider.create_storage_attempt(987_654_321, "latest")
        provider._instances[1] = web3
        with self.assertRaisesRegex(InvalidBlockError, "Block 1 was not found"):
            await provider.create_storage_attempt(1, 1)

    async def test_attempt_rejects_a_different_block_or_chain(self):
        attempt = self.make_attempt()

        with self.assertRaises(ValueError):
            await attempt.get_code(2, ADDRESS, 123)
        with self.assertRaises(ValueError):
            await attempt.get_code(1, ADDRESS, 124)


class SharedCodeReaderTests(unittest.IsolatedAsyncioTestCase):
    def make_reader(self, *responses):
        self.release = asyncio.Event()
        self.reads = 0
        pending = list(responses)
        test = self

        class Provider:
            async def get_code(self, _chain_id, _address, _block):
                test.reads += 1
                response = pending.pop(0)
                await test.release.wait()
                if isinstance(response, Exception):
                    raise response
                return response

        return SharedCodeReader(Provider())

    async def test_concurrent_and_later_reads_share_one_request(self):
        reader = self.make_reader(b"\x60")
        first = asyncio.create_task(reader.get_code(1, ADDRESS.upper(), 5))
        second = asyncio.create_task(reader.get_code(1, ADDRESS, 5))
        await asyncio.sleep(0)
        first.cancel()  # A caller that gives up leaves the read running.
        self.release.set()

        self.assertEqual(await second, b"\x60")
        self.assertEqual(await reader.get_code(1, ADDRESS, 5), b"\x60")
        self.assertEqual(self.reads, 1)

    async def test_a_failed_read_is_not_remembered(self):
        reader = self.make_reader(RPCError("eth_getCode", "timed out"), b"\x60")
        self.release.set()
        with self.assertRaises(RPCError):
            await reader.get_code(1, ADDRESS, 5)
        self.assertEqual(await reader.get_code(1, ADDRESS, 5), b"\x60")


if __name__ == "__main__":
    unittest.main()
