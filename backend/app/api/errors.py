"""Translate service failures into public API errors."""

import logging

from fastapi import HTTPException

from app.models.errors import (
    InvalidBlockError,
    NotAContractError,
    RPCError,
    TransactionNotFoundError,
    UnsupportedChainError,
    VerificationProviderError,
)
from app.services.storage_query import StorageQueryError

logger = logging.getLogger(__name__)


def api_error(exc: Exception) -> HTTPException:
    """Return the response for a failure without exposing provider details.

    Provider exceptions can quote the RPC URL, which holds a credential, so
    their text is logged by the provider and never sent to a client.
    """
    if isinstance(exc, StorageQueryError):
        status, code, message = 400, exc.code, str(exc)
    elif isinstance(exc, UnsupportedChainError):
        status, code, message = 400, "INVALID_CHAIN", str(exc)
    elif isinstance(exc, InvalidBlockError):
        status, code, message = 400, "INVALID_BLOCK", str(exc)
    elif isinstance(exc, NotAContractError):
        status, code, message = 404, "NOT_CONTRACT", str(exc)
    elif isinstance(exc, TransactionNotFoundError):
        status, code, message = 404, "TX_NOT_FOUND", "Transaction not found"
    elif isinstance(exc, RPCError):
        status, code, message = 502, "RPC_ERROR", "Upstream RPC request failed"
    elif isinstance(exc, VerificationProviderError):
        status, code = 502, "VERIFICATION_UNAVAILABLE"
        message = "Source verification services are unavailable"
    else:
        logger.error("Unexpected request failure", exc_info=exc)
        status, code, message = 500, "INTERNAL_ERROR", "Unexpected server error"
    return HTTPException(status_code=status, detail={"error": message, "code": code})
