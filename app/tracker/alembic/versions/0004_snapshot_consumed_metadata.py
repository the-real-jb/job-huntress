"""persist snapshot consumed metadata

Revision ID: 0004_snapshot_consumed_metadata
Revises: 0003_email_scan_state
Create Date: 2026-08-20 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004_snapshot_consumed_metadata"
down_revision: str | Sequence[str] | None = "0003_email_scan_state"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("posting_snapshot", schema=None) as batch_op:
        batch_op.add_column(sa.Column("title", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("company", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("posting_snapshot", schema=None) as batch_op:
        batch_op.drop_column("company")
        batch_op.drop_column("title")
