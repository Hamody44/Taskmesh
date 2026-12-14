"""media processing: sandbox input artifact references

Revision ID: 0016_media_processing
Revises: 0015_media_artifacts
Create Date: 2026-12-14
"""
from alembic import op
import sqlalchemy as sa

revision = "0016_media_processing"
down_revision = "0015_media_artifacts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sandbox_jobs",
                  sa.Column("media_artifact_ids", sa.JSON(), server_default="[]"))


def downgrade() -> None:
    op.drop_column("sandbox_jobs", "media_artifact_ids")
