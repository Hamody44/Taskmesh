"""task reply chains (parent_task_id)

Revision ID: 0005_task_replies
Revises: 0004_github_connector
Create Date: 2026-12-11
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_task_replies"
down_revision = "0004_github_connector"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("parent_task_id", sa.String(length=36), nullable=True))
    op.create_index(op.f("ix_tasks_parent_task_id"), "tasks", ["parent_task_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_tasks_parent_task_id"), table_name="tasks")
    op.drop_column("tasks", "parent_task_id")
