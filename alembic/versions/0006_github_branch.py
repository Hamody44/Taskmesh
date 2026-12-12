"""github branch selection for tasks

Revision ID: 0006_github_branch
Revises: 0005_task_replies
Create Date: 2026-12-11
"""
from alembic import op
import sqlalchemy as sa

revision = "0006_github_branch"
down_revision = "0005_task_replies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("github_branch", sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column("tasks", "github_branch")
