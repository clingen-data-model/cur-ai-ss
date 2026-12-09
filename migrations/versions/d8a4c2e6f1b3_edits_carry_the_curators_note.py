"""An edit carries the curator's note

`edits.note` is the note a curator gave for an edit. Most fields keep their
note inside the field's own evidence column; the six harmonized-variant fields
have no evidence column (harmonization gives one basis for the whole variant),
so until now an edit to one of them could not be explained. The note goes on
the edit's own row, beside who made it, when, and the value it replaced. Rows
written before this, and edits to fields that keep their note in evidence,
have NULL.

A nullable column added with plain ADD COLUMN, so no table is rebuilt and the
batch-operation foreign-key pragma dance does not apply.

Revision ID: d8a4c2e6f1b3
Revises: c7d3f1a9e5b2
Create Date: 2026-12-08 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'd8a4c2e6f1b3'
down_revision: Union[str, None] = 'c7d3f1a9e5b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    op.add_column('edits', sa.Column('note', sa.Text(), nullable=True))


def downgrade() -> None:
    # SQLite 3.35+ drops a column in place, without a rebuild.
    op.drop_column('edits', 'note')
