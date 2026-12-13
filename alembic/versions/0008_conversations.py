"""chat conversations: conversation and message tables, task link

Revision ID: 0008_conversations
Revises: 0007_sandbox
Create Date: 2026-12-13
"""
from alembic import op
import sqlalchemy as sa

revision = "0008_conversations"
down_revision = "0007_sandbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_conversations_created_at", "conversations", ["created_at"])
    op.create_index("ix_conversations_updated_at", "conversations", ["updated_at"])
    op.create_table(
        "messages",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("conversation_id", sa.String(length=36), nullable=False),
        sa.Column("role", sa.String(length=12), nullable=False, server_default="user"),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("task_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_messages_conversation_id", "messages", ["conversation_id"])
    op.create_index("ix_messages_task_id", "messages", ["task_id"])
    op.create_index("ix_messages_created_at", "messages", ["created_at"])
    op.add_column("tasks", sa.Column("conversation_id", sa.String(length=36), nullable=True))
    op.create_index("ix_tasks_conversation_id", "tasks", ["conversation_id"])


def downgrade() -> None:
    op.drop_index("ix_tasks_conversation_id", table_name="tasks")
    op.drop_column("tasks", "conversation_id")
    op.drop_index("ix_messages_created_at", table_name="messages")
    op.drop_index("ix_messages_task_id", table_name="messages")
    op.drop_index("ix_messages_conversation_id", table_name="messages")
    op.drop_table("messages")
    op.drop_index("ix_conversations_updated_at", table_name="conversations")
    op.drop_index("ix_conversations_created_at", table_name="conversations")
    op.drop_table("conversations")
