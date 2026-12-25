"""Drop the unused contracts table and index source lookups by code.

Layouts parsed before this revision are cleared because Vyper placement and
type parsing changed. They are rebuilt from the retained sources and compiler
artifacts.

Revision ID: 002
Revises: 001
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "002"
down_revision: Union[str, None] = "001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_index("idx_contracts_code_hash", table_name="contracts")
    op.drop_index("idx_contracts_chain_address", table_name="contracts")
    op.drop_table("contracts")
    op.create_index(
        "idx_contract_source_cache_code_hash",
        "contract_source_cache",
        ["chain_id", "code_hash", "code_address"],
        unique=False,
    )
    op.execute(sa.text("DELETE FROM historical_contract_resolutions"))


def downgrade() -> None:
    op.drop_index(
        "idx_contract_source_cache_code_hash",
        table_name="contract_source_cache",
    )
    op.create_table(
        "contracts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("chain_id", sa.Integer(), nullable=False),
        sa.Column("address", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=True),
        sa.Column("code_hash", sa.String(length=100), nullable=True),
        sa.Column("is_proxy", sa.Boolean(), nullable=True),
        sa.Column("proxy_type", sa.String(length=50), nullable=True),
        sa.Column("implementation_address", sa.String(length=100), nullable=True),
        sa.Column("is_verified", sa.Boolean(), nullable=True),
        sa.Column("verification_source", sa.String(length=50), nullable=True),
        sa.Column("compiler_version", sa.String(length=50), nullable=True),
        sa.Column(
            "compiler_artifact_fingerprint",
            sa.String(length=64),
            nullable=True,
        ),
        sa.Column("layout_provenance", sa.String(length=32), nullable=True),
        sa.Column("layout_source_address", sa.String(length=100), nullable=True),
        sa.Column("storage_layout", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.Column("source_checked_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_contracts_chain_address",
        "contracts",
        ["chain_id", "address"],
        unique=True,
    )
    op.create_index(
        "idx_contracts_code_hash",
        "contracts",
        ["code_hash"],
        unique=False,
    )
