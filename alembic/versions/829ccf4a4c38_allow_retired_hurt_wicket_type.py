"""allow retired_hurt wicket type

Revision ID: 829ccf4a4c38
Revises: PASTE_YOUR_CURRENT_down_revision_VALUE_HERE
"""
from alembic import op
import sqlalchemy as sa

revision = "829ccf4a4c38"
down_revision = "6a1e52fd6881"
branch_labels = None
depends_on = None

NEW = ("bowled", "caught", "lbw", "run_out", "stumped", "hit_wicket", "retired_out", "retired_hurt",
       "obstructing_field", "timed_out", "other")
OLD = tuple(v for v in NEW if v != "retired_hurt")
NAME = "ck_balls_wicket_type_valid"


def _rule(values):
    return "wicket_type IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    with op.batch_alter_table("balls") as batch_op:
        batch_op.drop_constraint(batch_op.f(NAME), type_="check")
        batch_op.create_check_constraint(batch_op.f(NAME), _rule(NEW))
    op.create_table(
        "scorer_locks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("match_id", sa.Integer(), sa.ForeignKey("matches.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("owner_id", sa.String(length=64), nullable=False),
        sa.Column("owner_label", sa.String(length=100), nullable=False),
        sa.Column("acquired_at", sa.DateTime(), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("match_id", name="uq_scorer_locks_match"),
    )
    op.create_table(
        "scoring_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("match_id", sa.Integer(), sa.ForeignKey("matches.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("action", sa.String(length=30), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("request_id", name="uq_scoring_requests_request_id"),
    )
    op.create_index("ix_scoring_requests_match", "scoring_requests", ["match_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_scoring_requests_match", table_name="scoring_requests")
    op.drop_table("scoring_requests")
    op.drop_table("scorer_locks")
    op.execute("DELETE FROM balls WHERE wicket_type = 'retired_hurt'")  # not allowed under the old rule
    with op.batch_alter_table("balls") as batch_op:
        batch_op.drop_constraint(batch_op.f(NAME), type_="check")
        batch_op.create_check_constraint(batch_op.f(NAME), _rule(OLD))