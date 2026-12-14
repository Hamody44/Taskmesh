"""message idempotency: client request keys

Revision ID: 0013_message_request_id
Revises: 0012_workspace_features
Create Date: 2026-12-14
"""
from alembic import op
import sqlalchemy as sa

revision = "0013_message_request_id"
down_revision = "0012_workspace_features"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("request_id", sa.String(80), nullable=True))
    op.create_index("ix_messages_request_id", "messages", ["request_id"])
    op.create_index(
        "ux_messages_conversation_request", "messages",
        ["conversation_id", "request_id"], unique=True,
    )


def downgrade() -> None:
    op.drop_index("ux_messages_conversation_request", table_name="messages")
    op.drop_index("ix_messages_request_id", table_name="messages")
    op.drop_column("messages", "request_id")
