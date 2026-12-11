"""discord user attribution for tasks

Revision ID: 0003_discord_user
Revises: 0002_cohere_openrouter
Create Date: 2026-02-14
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_discord_user"
down_revision = "0002_cohere_openrouter"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("discord_user_id", sa.String(length=32), nullable=True))
    op.create_index(op.f("ix_tasks_discord_user_id"), "tasks", ["discord_user_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_tasks_discord_user_id"), table_name="tasks")
    op.drop_column("tasks", "discord_user_id")
