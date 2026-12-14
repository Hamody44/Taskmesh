"""media jobs: asynchronous media generation tracking

Revision ID: 0014_media_jobs
Revises: 0013_message_request_id
Create Date: 2026-12-14
"""
from alembic import op
import sqlalchemy as sa

revision = "0014_media_jobs"
down_revision = "0013_message_request_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "media_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("conversation_id", sa.String(36)),
        sa.Column("message_id", sa.String(36)),
        sa.Column("task_id", sa.String(36)),
        sa.Column("media_type", sa.String(12), nullable=False),
        sa.Column("operation", sa.String(24), nullable=False),
        sa.Column("provider", sa.String(64)),
        sa.Column("model", sa.String(255)),
        sa.Column("provider_job_id", sa.String(512)),
        sa.Column("status", sa.String(20), nullable=False, server_default="created"),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("input_artifact_id", sa.String(36)),
        sa.Column("output_artifact_id", sa.String(36)),
        sa.Column("aspect_ratio", sa.String(12)),
        sa.Column("width", sa.Integer()),
        sa.Column("height", sa.Integer()),
        sa.Column("duration_seconds", sa.Float()),
        sa.Column("output_format", sa.String(12)),
        sa.Column("progress", sa.Float()),
        sa.Column("idempotency_key", sa.String(80)),
        sa.Column("attempt_number", sa.Integer(), server_default="0"),
        sa.Column("error_code", sa.String(64)),
        sa.Column("error_message", sa.Text()),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("submitted_at", sa.Float()),
        sa.Column("completed_at", sa.Float()),
        sa.Column("cancelled_at", sa.Float()),
        sa.Column("last_polled_at", sa.Float()),
    )
    op.create_index("ix_media_jobs_conversation_id", "media_jobs", ["conversation_id"])
    op.create_index("ix_media_jobs_message_id", "media_jobs", ["message_id"])
    op.create_index("ix_media_jobs_task_id", "media_jobs", ["task_id"])
    op.create_index("ix_media_jobs_provider_job_id", "media_jobs", ["provider_job_id"])
    op.create_index("ix_media_jobs_status", "media_jobs", ["status"])
    op.create_index("ix_media_jobs_created_at", "media_jobs", ["created_at"])
    op.create_index("ix_media_jobs_input_artifact_id", "media_jobs", ["input_artifact_id"])
    op.create_index("ix_media_jobs_output_artifact_id", "media_jobs", ["output_artifact_id"])
    op.create_index("ux_media_jobs_idempotency", "media_jobs", ["idempotency_key"], unique=True)


def downgrade() -> None:
    op.drop_index("ux_media_jobs_idempotency", table_name="media_jobs")
    op.drop_index("ix_media_jobs_output_artifact_id", table_name="media_jobs")
    op.drop_index("ix_media_jobs_input_artifact_id", table_name="media_jobs")
    op.drop_index("ix_media_jobs_created_at", table_name="media_jobs")
    op.drop_index("ix_media_jobs_status", table_name="media_jobs")
    op.drop_index("ix_media_jobs_provider_job_id", table_name="media_jobs")
    op.drop_index("ix_media_jobs_task_id", table_name="media_jobs")
    op.drop_index("ix_media_jobs_message_id", table_name="media_jobs")
    op.drop_index("ix_media_jobs_conversation_id", table_name="media_jobs")
    op.drop_table("media_jobs")
