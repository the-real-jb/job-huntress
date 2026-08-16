"""email scan state

Revision ID: 0003_email_scan_state
Revises: 0002_recruiter_slice
Create Date: 2026-08-16 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003_email_scan_state"
down_revision: str | Sequence[str] | None = "0002_recruiter_slice"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "email_scan_state",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("imap_host", sa.String(), nullable=False),
        sa.Column("imap_user", sa.String(), nullable=False),
        sa.Column("folder", sa.String(), nullable=False),
        sa.Column("last_seen_uid", sa.Integer(), nullable=False),
        sa.Column("last_scanned_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "imap_host", "imap_user", "folder", name="uq_email_scan_state_host_user_folder"
        ),
    )


def downgrade() -> None:
    op.drop_table("email_scan_state")
