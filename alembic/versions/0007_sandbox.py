"""remote sandbox execution for tasks

Revision ID: 0007_sandbox
Revises: 0006_github_branch
Create Date: 2026-12-12
"""
from alembic import op
import sqlalchemy as sa

revision = "0007_sandbox"
down_revision = "0006_github_branch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "tasks",
        sa.Column("sandbox", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "sandbox_jobs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("task_id", sa.String(length=36), nullable=False, index=True),
        sa.Column("script", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="queued", index=True),
        sa.Column("output", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("worker_id", sa.String(length=255), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("next_attempt_at", sa.Float(), nullable=True),
        sa.Column("lease_until", sa.Float(), nullable=True),
        sa.Column("created_at", sa.Float(), nullable=False, index=True),
        sa.Column("updated_at", sa.Float(), nullable=True),
        sa.Column("completed_at", sa.Float(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("sandbox_jobs")
    op.drop_column("tasks", "sandbox")
