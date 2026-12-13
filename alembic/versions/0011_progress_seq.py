"""progress sequence for duplicate-suppression on sandbox progress reports.

Revision ID: 0011_progress_seq
Revises: 0010_sandbox_files
Create Date: 2026-12-13
"""
from alembic import op
import sqlalchemy as sa

revision = "0011_progress_seq"
down_revision = "0010_sandbox_files"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sandbox_jobs", sa.Column("progress_seq", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("sandbox_jobs", "progress_seq")
