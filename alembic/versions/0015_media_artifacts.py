"""media artifacts: disk-backed media result references

Revision ID: 0015_media_artifacts
Revises: 0014_media_jobs
Create Date: 2026-12-14
"""
from alembic import op
import sqlalchemy as sa

revision = "0015_media_artifacts"
down_revision = "0014_media_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "media_artifacts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("conversation_id", sa.String(36)),
        sa.Column("message_id", sa.String(36)),
        sa.Column("media_job_id", sa.String(36)),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("mime_type", sa.String(100), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_path", sa.String(512), nullable=False),
        sa.Column("media_type", sa.String(12), nullable=False),
        sa.Column("width", sa.Integer()),
        sa.Column("height", sa.Integer()),
        sa.Column("duration_seconds", sa.Float()),
        sa.Column("provider", sa.String(64)),
        sa.Column("provider_metadata", sa.JSON()),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_index("ix_media_artifacts_conversation_id", "media_artifacts", ["conversation_id"])
    op.create_index("ix_media_artifacts_message_id", "media_artifacts", ["message_id"])
    op.create_index("ix_media_artifacts_media_job_id", "media_artifacts", ["media_job_id"])
    op.create_index("ix_media_artifacts_created_at", "media_artifacts", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_media_artifacts_created_at", table_name="media_artifacts")
    op.drop_index("ix_media_artifacts_media_job_id", table_name="media_artifacts")
    op.drop_index("ix_media_artifacts_message_id", table_name="media_artifacts")
    op.drop_index("ix_media_artifacts_conversation_id", table_name="media_artifacts")
    op.drop_table("media_artifacts")
