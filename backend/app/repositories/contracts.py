"""Contract repository for database operations."""

from datetime import datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession
from web3 import Web3

from app.models.database import HistoricalContractResolution
from app.models.domain import ContractMetadata, StorageLayout


def _checksum(address: Optional[str]) -> Optional[str]:
    return Web3.to_checksum_address(address) if address else None


class ContractRepository:
    """Repository for contract metadata at an exact block."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_at_block(
        self, chain_id: int, address: str, block_number: int
    ) -> Optional[HistoricalContractResolution]:
        result = await self.session.execute(
            select(HistoricalContractResolution).where(
                HistoricalContractResolution.chain_id == chain_id,
                HistoricalContractResolution.address == address.lower(),
                HistoricalContractResolution.block_number == block_number,
            )
        )
        return result.scalar_one_or_none()

    async def save_at_block(
        self, metadata: ContractMetadata, block_number: int
    ) -> HistoricalContractResolution:
        layout = (
            metadata.storage_layout
            if isinstance(metadata.storage_layout, dict)
            else metadata.storage_layout.to_dict()
            if metadata.storage_layout
            else None
        )
        values = {
            "chain_id": metadata.chain_id,
            "address": metadata.address.lower(),
            "block_number": block_number,
            "code_hash": metadata.code_hash,
            "is_proxy": metadata.is_proxy,
            "proxy_type": metadata.proxy_type,
            "implementation_address": (
                metadata.implementation_address.lower()
                if metadata.implementation_address
                else None
            ),
            "is_verified": metadata.is_verified,
            "verification_source": metadata.verification_source,
            "name": metadata.name,
            "compiler_version": metadata.compiler_version,
            "compiler_artifact_fingerprint": metadata.compiler_artifact_fingerprint,
            "layout_provenance": metadata.layout_provenance,
            "layout_source_address": (
                metadata.layout_source_address.lower()
                if metadata.layout_source_address
                else None
            ),
            "storage_layout": layout,
            "source_checked_at": datetime.utcnow(),
        }
        stmt = insert(HistoricalContractResolution).values(**values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["chain_id", "address", "block_number"],
            set_=values,
        )
        await self.session.execute(stmt)
        await self.session.commit()
        return await self.get_at_block(metadata.chain_id, metadata.address, block_number)

    def to_metadata(self, contract: HistoricalContractResolution) -> ContractMetadata:
        """Convert database model to domain model."""
        storage_layout = None
        if contract.storage_layout:
            storage_layout = StorageLayout.from_dict(contract.storage_layout)

        return ContractMetadata(
            chain_id=contract.chain_id,
            address=_checksum(contract.address),
            code_hash=contract.code_hash,
            is_proxy=contract.is_proxy,
            proxy_type=contract.proxy_type,
            implementation_address=_checksum(contract.implementation_address),
            is_verified=contract.is_verified,
            verification_source=contract.verification_source,
            name=contract.name,
            compiler_version=contract.compiler_version,
            storage_layout=storage_layout,
            compiler_artifact_fingerprint=contract.compiler_artifact_fingerprint,
            layout_provenance=contract.layout_provenance,
            layout_source_address=_checksum(contract.layout_source_address),
        )
