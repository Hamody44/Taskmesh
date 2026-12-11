"""github connector fields for tasks

Revision ID: 0004_github_connector
Revises: 0003_discord_user
Create Date: 2026-12-11
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_github_connector"
down_revision = "0003_discord_user"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("github_repo", sa.String(length=255), nullable=True))
    op.add_column("tasks", sa.Column("github_read_paths", sa.JSON(), nullable=True))
    op.add_column("tasks", sa.Column("github_write_path", sa.String(length=512), nullable=True))
    op.add_column("tasks", sa.Column("github_status", sa.String(length=20),
                                     nullable=False, server_default="not_ready"))
    op.add_column("tasks", sa.Column("github_link", sa.String(length=1024), nullable=True))
    op.add_column("tasks", sa.Column("github_error", sa.Text(), nullable=True))
    op.add_column("tasks", sa.Column("github_attempt_count", sa.Integer(), nullable=False,
                                     server_default="0"))
    op.add_column("tasks", sa.Column("github_next_attempt_at", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("tasks", "github_next_attempt_at")
    op.drop_column("tasks", "github_attempt_count")
    op.drop_column("tasks", "github_error")
    op.drop_column("tasks", "github_link")
    op.drop_column("tasks", "github_status")
    op.drop_column("tasks", "github_write_path")
    op.drop_column("tasks", "github_read_paths")
    op.drop_column("tasks", "github_repo")
