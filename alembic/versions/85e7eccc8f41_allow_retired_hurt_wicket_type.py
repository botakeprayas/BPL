"""allow retired_hurt wicket type

Revision ID: 85e7eccc8f41
Revises: ae3d4ae2bfac
Create Date: 2026-11-28 19:51:05.503426

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '85e7eccc8f41'
down_revision: Union[str, None] = 'ae3d4ae2bfac'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
