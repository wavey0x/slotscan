"""Drop the per-block contract resolutions.

A layout follows from a contract's exact code, not from the block it was read
at. The API now remembers layouts by code in memory and rebuilds them from the
retained sources and compiler artifacts.

Revision ID: 003
Revises: 002
"""

from typing import Sequence, Union

from alembic import op


revision: str = "003"
down_revision: Union[str, None] = "002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_index(
        "idx_historical_contract_resolution_lookup",
        table_name="historical_contract_resolutions",
    )
    op.drop_table("historical_contract_resolutions")


def downgrade() -> None:
    raise NotImplementedError("Schema changes are hard cutovers")
