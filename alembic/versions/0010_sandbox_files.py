"""sandbox files: downloadable outputs of sandbox executions.

Revision ID: 0010_sandbox_files
Revises: 0009_sandbox_partial
Create Date: 2026-12-13
"""
from alembic import op
import sqlalchemy as sa

revision = "0010_sandbox_files"
down_revision = "0009_sandbox_partial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sandbox_files",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("task_id", sa.String(length=36), nullable=False, index=True),
        sa.Column("message_id", sa.String(length=36), nullable=True, index=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=100), nullable=False,
                  server_default="application/octet-stream"),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False, index=True),
    )


def downgrade() -> None:
    op.drop_table("sandbox_files")
