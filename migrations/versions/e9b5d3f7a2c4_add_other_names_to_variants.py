"""add other_names to variants

Revision ID: e9b5d3f7a2c4
Revises: d8a4c2e6f1b3
Create Date: 2026-12-17 12:30:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'e9b5d3f7a2c4'
down_revision: Union[str, None] = 'd8a4c2e6f1b3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Plain ADD COLUMN, no batch: `variants` has CASCADE dependents
    # (harmonized_variants, annotated_variants, occurrences), and recreating
    # it would delete them. Existing rows get the empty list.
    op.add_column(
        'variants',
        sa.Column(
            'other_names', sa.JSON(), nullable=False, server_default=sa.text("'[]'")
        ),
    )
    op.add_column(
        'variants',
        sa.Column(
            'other_names_evidence',
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )


def downgrade() -> None:
    op.drop_column('variants', 'other_names_evidence')
    op.drop_column('variants', 'other_names')
