import logging
import unittest

from app.api.errors import api_error
from app.api.routes.transactions import _implementation_addresses
from app.models.errors import (
    InvalidBlockError,
    NotAContractError,
    RPCError,
    TransactionNotFoundError,
    UnsupportedChainError,
    VerificationProviderError,
)
from app.services.storage_query import StorageQueryError


class ApiErrorTests(unittest.TestCase):
    def test_each_failure_has_one_status_and_code(self):
        cases = (
            (StorageQueryError("INVALID_KEY", "Bad key"), 400, "INVALID_KEY"),
            (UnsupportedChainError(5), 400, "INVALID_CHAIN"),
            (InvalidBlockError("Block 1 was not found"), 400, "INVALID_BLOCK"),
            (NotAContractError("0x1"), 404, "NOT_CONTRACT"),
            (TransactionNotFoundError("0x1"), 404, "TX_NOT_FOUND"),
            (RPCError("eth_call", "private"), 502, "RPC_ERROR"),
            (
                VerificationProviderError(["private"]),
                502,
                "VERIFICATION_UNAVAILABLE",
            ),
        )
        for failure, status, code in cases:
            with self.subTest(code=code):
                response = api_error(failure)
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.detail["code"], code)
                self.assertNotIn("private", response.detail["error"])

    def test_unexpected_failures_are_logged_and_not_described(self):
        with self.assertLogs("app.api.errors", logging.ERROR):
            response = api_error(KeyError("private"))
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("private", str(response.detail))


class ImplementationAddressTests(unittest.TestCase):
    def test_addresses_differing_only_in_case_are_listed_once(self):
        owner = "0x" + "aa" * 20
        logic = "0x" + "bb" * 20
        self.assertEqual(
            _implementation_addresses(owner, logic.upper().replace("X", "x"), [owner, logic]),
            ["0xbBbBBBBbbBBBbbbBbbBbbbbBBbBbbbbBbBbbBBbB"],
        )


if __name__ == "__main__":
    unittest.main()
