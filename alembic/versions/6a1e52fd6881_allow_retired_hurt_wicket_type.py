"""allow retired_hurt wicket type

Revision ID: 6a1e52fd6881
Revises: 85e7eccc8f41
Create Date: 2026-12-08 22:17:43.117334

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '6a1e52fd6881'
down_revision: Union[str, None] = '85e7eccc8f41'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
