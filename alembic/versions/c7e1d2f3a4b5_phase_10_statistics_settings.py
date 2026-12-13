"""Phase 10 statistics settings

Revision ID: c7e1d2f3a4b5
Revises: 829ccf4a4c38
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c7e1d2f3a4b5"
down_revision: Union[str, None] = "829ccf4a4c38"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("seasons", schema=None) as batch_op:
        batch_op.add_column(sa.Column(
            "tie_breaker_order",
            sa.String(length=100),
            server_default="nrr,head_to_head,wins",
            nullable=False,
        ))
    with op.batch_alter_table("rule_sets", schema=None) as batch_op:
        batch_op.add_column(sa.Column("mvp_run_points", sa.Integer(), server_default="1", nullable=False))
        batch_op.add_column(sa.Column("mvp_wicket_points", sa.Integer(), server_default="20", nullable=False))
        batch_op.add_column(sa.Column("mvp_four_points", sa.Integer(), server_default="5", nullable=False))
        batch_op.add_column(sa.Column("mvp_six_points", sa.Integer(), server_default="10", nullable=False))
        batch_op.add_column(sa.Column("mvp_pom_points", sa.Integer(), server_default="25", nullable=False))


def downgrade() -> None:
    with op.batch_alter_table("rule_sets", schema=None) as batch_op:
        batch_op.drop_column("mvp_pom_points")
        batch_op.drop_column("mvp_six_points")
        batch_op.drop_column("mvp_four_points")
        batch_op.drop_column("mvp_wicket_points")
        batch_op.drop_column("mvp_run_points")
    with op.batch_alter_table("seasons", schema=None) as batch_op:
        batch_op.drop_column("tie_breaker_order")
