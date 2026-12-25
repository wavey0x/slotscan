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
    raise NotImplementedError("Schema changes are hard cutovers")
