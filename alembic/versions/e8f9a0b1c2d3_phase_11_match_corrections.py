"""Phase 11: lock completed matches for safe corrections.

Revision ID: e8f9a0b1c2d3
Revises: c7e1d2f3a4b5
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e8f9a0b1c2d3"
down_revision: Union[str, None] = "c7e1d2f3a4b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("matches", schema=None) as batch_op:
        batch_op.add_column(sa.Column(
            "is_locked",
            sa.Boolean(),
            server_default=sa.text("0"),
            nullable=False,
        ))
    op.execute("UPDATE matches SET is_locked = 1 WHERE status = 'completed'")


def downgrade() -> None:
    with op.batch_alter_table("matches", schema=None) as batch_op:
        batch_op.drop_column("is_locked")
