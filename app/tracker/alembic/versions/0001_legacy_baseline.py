"""Legacy baseline.

Revision ID: 0001_legacy_baseline
Revises:
Create Date: 2026-08-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_legacy_baseline"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "joblead",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("source_url", sa.String(), nullable=True),
        sa.Column("role_title", sa.String(), nullable=True),
        sa.Column("company", sa.String(), nullable=True),
        sa.Column("location", sa.String(), nullable=True),
        sa.Column("remote_status", sa.String(), nullable=True),
        sa.Column("contract_type", sa.String(), nullable=True),
        sa.Column("compensation_text", sa.String(), nullable=True),
        sa.Column("min_hourly_rate", sa.Float(), nullable=True),
        sa.Column("max_hourly_rate", sa.Float(), nullable=True),
        sa.Column("annual_salary_min", sa.Float(), nullable=True),
        sa.Column("annual_salary_max", sa.Float(), nullable=True),
        sa.Column("description_raw", sa.String(), nullable=False),
        sa.Column("description_clean", sa.String(), nullable=False),
        sa.Column("date_found", sa.Date(), nullable=False),
        sa.Column("date_posted", sa.Date(), nullable=True),
        sa.Column("date_applied", sa.Date(), nullable=True),
        sa.Column("follow_up_date", sa.Date(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "NEW",
                "REVIEWED",
                "APPLY_NOW",
                "DRAFTED",
                "APPLIED",
                "FOLLOW_UP_DUE",
                "INTERVIEWING",
                "REJECTED",
                "CLOSED",
                "SKIP",
                name="applicationstatus",
            ),
            nullable=False,
        ),
        sa.Column("fit_score", sa.Integer(), nullable=True),
        sa.Column("fit_grade", sa.String(), nullable=True),
        sa.Column("resume_variant", sa.String(), nullable=True),
        sa.Column("risk_level", sa.String(), nullable=True),
        sa.Column("red_flags", sa.JSON(), nullable=True),
        sa.Column("matched_keywords", sa.JSON(), nullable=True),
        sa.Column("missing_keywords", sa.JSON(), nullable=True),
        sa.Column("score_breakdown", sa.JSON(), nullable=True),
        sa.Column("notes", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "applicationpacketrow",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("job_lead_id", sa.String(), nullable=False),
        sa.Column("resume_variant", sa.String(), nullable=False),
        sa.Column("tailored_summary", sa.String(), nullable=False),
        sa.Column("recruiter_message", sa.String(), nullable=False),
        sa.Column("cover_letter", sa.String(), nullable=True),
        sa.Column("application_notes", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("export_path", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["job_lead_id"], ["joblead.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_applicationpacketrow_job_lead_id", "applicationpacketrow", ["job_lead_id"], unique=False
    )
    op.create_table(
        "auditevent",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("event_type", sa.String(), nullable=False),
        sa.Column("job_lead_id", sa.String(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_auditevent_event_type", "auditevent", ["event_type"], unique=False)
    op.create_index("ix_auditevent_job_lead_id", "auditevent", ["job_lead_id"], unique=False)
    op.create_table(
        "schemaversion",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    schema_version = sa.table("schemaversion", sa.column("id"), sa.column("version"))
    op.bulk_insert(schema_version, [{"id": 1, "version": 1}])


def downgrade() -> None:
    op.drop_table("auditevent")
    op.drop_index("ix_applicationpacketrow_job_lead_id", table_name="applicationpacketrow")
    op.drop_table("applicationpacketrow")
    op.drop_table("schemaversion")
    op.drop_table("joblead")
