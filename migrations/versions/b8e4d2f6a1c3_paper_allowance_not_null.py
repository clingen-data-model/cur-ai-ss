"""users.max_papers is always a number: there is no unlimited upload allowance

max_papers counts the uploads an account has left; NULL meant unlimited. Admins
now grant uploads from the admin page instead, so every account has a count.
A NULL left over (dev-caa had none on 2026-12-01) becomes 10, the count a new
account starts with.

Making the column NOT NULL rebuilds users on SQLite, and paper_review_assignees
references users with ON DELETE CASCADE, so foreign keys go off first -- via
autocommit_block, since PRAGMA foreign_keys is a no-op inside alembic's open
transaction (see CLAUDE.md, Migrations).

Revision ID: b8e4d2f6a1c3
Revises: f7c2a9e4b1d6
Create Date: 2026-12-01 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'b8e4d2f6a1c3'
down_revision: Union[str, None] = 'f7c2a9e4b1d6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_ALLOWANCE = 10


def _set_nullable(nullable: bool) -> None:
    connection = op.get_bind()
    with op.get_context().autocommit_block():
        connection.exec_driver_sql('PRAGMA foreign_keys = OFF')
    try:
        with op.batch_alter_table('users', schema=None) as batch_op:
            batch_op.alter_column(
                'max_papers',
                existing_type=sa.Integer(),
                nullable=nullable,
                existing_server_default=sa.text(str(DEFAULT_ALLOWANCE)),
            )
    finally:
        with op.get_context().autocommit_block():
            connection.exec_driver_sql('PRAGMA foreign_keys = ON')


def upgrade() -> None:
    op.execute(
        f'UPDATE users SET max_papers = {DEFAULT_ALLOWANCE} WHERE max_papers IS NULL'
    )
    _set_nullable(False)


def downgrade() -> None:
    _set_nullable(True)
