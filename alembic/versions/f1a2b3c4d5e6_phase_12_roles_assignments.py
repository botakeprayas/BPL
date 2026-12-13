"""Phase 12 roles and per-match scorer assignments.

Revision ID: f1a2b3c4d5e6
Revises: e8f9a0b1c2d3
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f1a2b3c4d5e6"
down_revision: Union[str, None] = "e8f9a0b1c2d3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "scorer_assignments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("match_id", sa.Integer(), sa.ForeignKey("matches.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scorer_id", sa.String(length=64), nullable=False),
        sa.Column("scorer_label", sa.String(length=100), nullable=False),
        sa.Column("assigned_by", sa.String(length=100), server_default="admin", nullable=False),
        sa.UniqueConstraint("match_id", "scorer_id", name="uq_scorer_assignment_match_scorer"),
    )
    op.create_index("ix_scorer_assignments_match", "scorer_assignments", ["match_id"])


def downgrade() -> None:
    op.drop_index("ix_scorer_assignments_match", table_name="scorer_assignments")
    op.drop_table("scorer_assignments")
