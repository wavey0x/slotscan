"""Transaction API routes."""

import re

from fastapi import APIRouter, Depends, HTTPException, Response

from app.api.dependencies import (
    get_transaction_history_service,
    get_transaction_response_cache,
)
from app.api.slot_responses import group_changes_by_slot
from app.models.api import (
    ContractHistoryCountsResponse,
    ContractHistoryResponse,
    ContractResolutionResponse,
    GlobalStorageEventReferenceResponse,
    SlotChangeResponse,
    TransactionCapabilitiesResponse,
    TransactionStorageHistoryResponse,
    TransactionSummaryResponse,
)
from app.models.errors import (
    RPCError,
    TraceNotAvailableError,
    TransactionNotFoundError,
)
from app.services.transaction_receipt import ReceiptIdentity
from app.services.transaction_history import TransactionHistoryService
from app.services.transaction_response_cache import (
    TransactionResponseCache,
    TransactionResponseKey,
)

router = APIRouter(prefix="/api/slotscan/tx", tags=["transactions"])


def _history_counts(slots: list[SlotChangeResponse]) -> ContractHistoryCountsResponse:
    events = [event for slot in slots for event in slot.changes]
    classifications = [slot.classification for slot in slots]
    return ContractHistoryCountsResponse(
        slots_written=len(slots),
        sstore_events=len(events),
        net_changed_slots=classifications.count("net_changed"),
        restored_slots=classifications.count("restored"),
        reverted_only_slots=classifications.count("reverted_only"),
        noop_only_slots=classifications.count("noop_only"),
        reverted_writes=sum(
            event.frame_outcome == "reverted" for event in events
        ),
        noop_writes=sum(event.changed_value is False for event in events),
    )


def _empty_transaction_history(
    *,
    chain_id: int,
    tx_hash: str,
    receipt: dict,
    degraded_reason: str = "tracer_unavailable",
) -> TransactionStorageHistoryResponse:
    status_value = receipt.get("status", 1)
    status_int = int(status_value, 16) if isinstance(status_value, str) else int(status_value)
    block_value = receipt.get("blockNumber", 0)
    block_number = int(block_value, 16) if isinstance(block_value, str) else int(block_value)
    return TransactionStorageHistoryResponse(
        chain_id=chain_id,
        tx_hash=tx_hash.lower(),
        block_number=block_number,
        status="success" if status_int == 1 else "reverted",
        from_address=str(receipt.get("from")).lower() if receipt.get("from") else None,
        to_address=str(receipt.get("to")).lower() if receipt.get("to") else None,
        created_contract=(
            str(receipt.get("contractAddress")).lower()
            if receipt.get("contractAddress")
            else None
        ),
        capabilities=TransactionCapabilitiesResponse(
            write_history_complete=False,
            values_complete=False,
            rollback_classification_complete=False,
            execution_order_available=False,
            final_state_values_available=False,
            state_reconciliation_complete=False,
            address_attribution_complete=False,
            code_attribution_complete=False,
        ),
        summary=TransactionSummaryResponse(
            storage_owners=0,
            slots_written=0,
            sstore_events=0,
            net_changed_slots=0,
            restored_slots=0,
            reverted_only_slots=0,
            noop_only_slots=0,
            reverted_writes=0,
            noop_writes=0,
            resolved_slots=0,
        ),
        contracts=[],
        global_order=None,
        is_complete=False,
        trace_unavailable=True,
        degraded_reason=degraded_reason,
    )


async def _build_transaction_storage_history(
    chain_id: int,
    tx_hash: str,
    include_global_order: bool,
    history_service: TransactionHistoryService,
    receipt: dict,
) -> TransactionStorageHistoryResponse:
    try:
        analysis = await history_service.analyze(
            chain_id,
            tx_hash,
            receipt=receipt,
        )
    except TransactionNotFoundError:
        raise HTTPException(
            status_code=404,
            detail={"error": "Transaction not found", "code": "TX_NOT_FOUND"},
        )
    except TraceNotAvailableError as exc:
        degraded_reason = (
            "trace_limit"
            if any(
                marker in exc.reason.lower()
                for marker in ("limit", "exceed", "too large")
            )
            else "tracer_unavailable"
        )
        return _empty_transaction_history(
            chain_id=chain_id,
            tx_hash=tx_hash,
            receipt=receipt,
            degraded_reason=degraded_reason,
        )
    except RPCError:
        raise HTTPException(
            status_code=502,
            detail={"error": "Upstream RPC request failed", "code": "RPC_ERROR"},
        )

    artifact = analysis.artifact
    journal = analysis.journal
    contract_responses: list[ContractHistoryResponse] = []

    for projection in analysis.contracts:
        metadata = projection.metadata
        slots = group_changes_by_slot(
            projection.diff.changes,
            storage_address=projection.storage_address,
        )
        counts = _history_counts(slots)
        resolved = sum(
            bool(slot.variable_path or slot.variable_name) for slot in slots
        )
        steps = [
            event.step
            for slot in slots
            for event in slot.changes
            if event.step is not None
        ]
        implementations = []
        if metadata and metadata.implementation_address:
            implementations.append(metadata.implementation_address)
        implementations.extend(
            address
            for address in projection.code_addresses
            if address.lower() != projection.storage_address.lower()
        )
        contract_responses.append(
            ContractHistoryResponse(
                storage_address=projection.storage_address,
                name=projection.display_name,
                is_proxy=metadata.is_proxy if metadata else False,
                is_verified=metadata.is_verified if metadata else False,
                layout_provenance=(
                    metadata.layout_provenance if metadata else None
                ),
                layout_source_address=(
                    metadata.layout_source_address if metadata else None
                ),
                implementation_addresses=list(dict.fromkeys(implementations)),
                code_addresses=list(projection.code_addresses),
                first_write_step=min(steps) if steps else None,
                last_write_step=max(steps) if steps else None,
                layout_available=bool(projection.layouts_by_code_address),
                resolution_status=projection.resolution_status,
                resolution=ContractResolutionResponse(
                    resolved=resolved,
                    total=len(slots),
                ),
                counts=counts,
                errors=list(projection.errors),
                slots=slots,
            )
        )

    all_slots = [slot for contract in contract_responses for slot in contract.slots]
    all_events = [event for slot in all_slots for event in slot.changes]
    classifications = [slot.classification for slot in all_slots]
    capabilities = artifact.capabilities
    persistent_event_count = sum(
        event.namespace.value == "persistent" for event in journal.events
    )
    response_complete = (
        capabilities.get("write_history_complete", False)
        and capabilities.get("address_attribution_complete", False)
        and capabilities.get("code_attribution_complete", False)
        and persistent_event_count <= history_service.settings.max_sstore_ops
    )

    global_order = None
    if include_global_order and journal.capabilities.execution_order:
        references: list[GlobalStorageEventReferenceResponse] = []
        ordinal = 0
        for contract in contract_responses:
            for slot in contract.slots:
                for event_index, event in enumerate(slot.changes):
                    references.append(
                        GlobalStorageEventReferenceResponse(
                            ordinal=ordinal,
                            step=event.step,
                            storage_address=contract.storage_address,
                            slot=slot.slot,
                            event_index=event_index,
                        )
                    )
                    ordinal += 1
        references.sort(
            key=lambda item: (
                item.step if item.step is not None else 2**63 - 1,
                item.ordinal,
            )
        )
        global_order = references

    return TransactionStorageHistoryResponse(
        chain_id=artifact.chain_id,
        tx_hash=artifact.tx_hash,
        block_number=artifact.block_number,
        status="success" if artifact.root_succeeded else "reverted",
        from_address=artifact.transaction_from,
        to_address=artifact.transaction_to,
        created_contract=artifact.created_contract,
        capabilities=TransactionCapabilitiesResponse(
            write_history_complete=capabilities.get(
                "write_history_complete", False
            ),
            values_complete=journal.capabilities.write_old_values,
            rollback_classification_complete=journal.capabilities.frame_outcomes,
            execution_order_available=journal.capabilities.execution_order,
            final_state_values_available=journal.capabilities.final_state_values,
            state_reconciliation_complete=(
                journal.capabilities.state_reconciliation
            ),
            address_attribution_complete=capabilities.get(
                "address_attribution_complete", False
            ),
            code_attribution_complete=capabilities.get(
                "code_attribution_complete", False
            ),
        ),
        summary=TransactionSummaryResponse(
            storage_owners=len(contract_responses),
            slots_written=len(all_slots),
            sstore_events=len(all_events),
            net_changed_slots=classifications.count("net_changed"),
            restored_slots=classifications.count("restored"),
            reverted_only_slots=classifications.count("reverted_only"),
            noop_only_slots=classifications.count("noop_only"),
            reverted_writes=sum(
                event.frame_outcome == "reverted" for event in all_events
            ),
            noop_writes=sum(event.changed_value is False for event in all_events),
            resolved_slots=sum(
                contract.resolution.resolved for contract in contract_responses
            ),
        ),
        contracts=contract_responses,
        global_order=global_order,
        is_complete=response_complete,
        trace_unavailable=False,
        degraded_reason=capabilities.get("degraded_reason"),
    )


def _response_cache_policy(
    response: TransactionStorageHistoryResponse,
    terminal_ttl_seconds: float,
) -> tuple[bool, float | None]:
    if (
        not response.is_complete
        or response.trace_unavailable
        or response.degraded_reason is not None
    ):
        return False, None

    if all(
        contract.resolution_status == "resolved"
        and contract.is_verified
        and contract.layout_available
        and not contract.errors
        for contract in response.contracts
    ):
        return True, None
    if (
        terminal_ttl_seconds <= 0
        or not any(
            contract.resolution_status == "no_verified_source"
            for contract in response.contracts
        )
    ):
        return False, None

    for contract in response.contracts:
        if contract.errors:
            return False, None
        if contract.resolution_status == "no_verified_source":
            continue
        if not (
            contract.resolution_status == "resolved"
            and contract.is_verified
            and contract.layout_available
        ):
            return False, None
    return True, terminal_ttl_seconds


def _serialized_response(
    response: TransactionStorageHistoryResponse,
) -> bytes:
    return response.model_dump_json().encode()


@router.get(
    "/{chain_id}/{tx_hash}",
    response_model=TransactionStorageHistoryResponse,
)
async def get_transaction_storage_history(
    chain_id: int,
    tx_hash: str,
    include_global_order: bool = False,
    history_service: TransactionHistoryService = Depends(
        get_transaction_history_service
    ),
    response_cache: TransactionResponseCache = Depends(
        get_transaction_response_cache
    ),
):
    """Analyze persistent writes across every storage owner in a transaction."""
    if not re.fullmatch(r"0x[a-fA-F0-9]{64}", tx_hash):
        raise HTTPException(
            status_code=400,
            detail={"error": "Invalid transaction hash", "code": "INVALID_TX_HASH"},
        )

    try:
        receipt = await history_service.tracer.rpc_client.get_receipt(
            chain_id,
            tx_hash,
        )
        receipt_identity = ReceiptIdentity.from_receipt(receipt)
    except TransactionNotFoundError:
        raise HTTPException(
            status_code=404,
            detail={"error": "Transaction not found", "code": "TX_NOT_FOUND"},
        )
    except RPCError:
        raise HTTPException(
            status_code=502,
            detail={"error": "Upstream RPC request failed", "code": "RPC_ERROR"},
        )

    key = TransactionResponseKey(
        chain_id=chain_id,
        tx_hash=tx_hash.lower(),
        receipt=receipt_identity,
        include_global_order=include_global_order,
    )
    cached = response_cache.get(key)
    if cached is not None:
        return Response(content=cached, media_type="application/json")

    async with response_cache.hold(key):
        cached = response_cache.peek(key)
        if cached is not None:
            response_cache.coalesced_hits += 1
            return Response(content=cached, media_type="application/json")

        response = await _build_transaction_storage_history(
            chain_id=chain_id,
            tx_hash=tx_hash,
            include_global_order=include_global_order,
            history_service=history_service,
            receipt=receipt,
        )
        cacheable, ttl_seconds = _response_cache_policy(
            response,
            response_cache.terminal_response_ttl_seconds,
        )
        if not cacheable:
            return response

        body = _serialized_response(response)
        response_cache.put(key, body, ttl_seconds=ttl_seconds)
        return Response(content=body, media_type="application/json")
