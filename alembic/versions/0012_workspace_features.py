"""workspace features: project memory, plans, approvals, diffs, task controls

Revision ID: 0012_workspace_features
Revises: 0011_progress_seq
Create Date: 2026-12-14
"""
from alembic import op
import sqlalchemy as sa

revision = "0012_workspace_features"
down_revision = "0011_progress_seq"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_memory",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), nullable=True),
        sa.Column("key", sa.String(255), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("category", sa.String(30), nullable=True),
        sa.Column("source", sa.String(30), nullable=True),
        sa.Column("confidence", sa.String(20), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.Float(), nullable=True),
        sa.Column("updated_at", sa.Float(), nullable=True),
    )
    op.create_index("ix_project_memory_project_id", "project_memory", ["project_id"])
    op.create_table(
        "plans",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("conversation_id", sa.String(36), nullable=True),
        sa.Column("message_id", sa.String(36), nullable=True),
        sa.Column("task_id", sa.String(36), nullable=True),
        sa.Column("intent", sa.String(40), nullable=True),
        sa.Column("requires_sandbox", sa.Boolean(), nullable=True),
        sa.Column("title", sa.String(255), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("risk", sa.String(10), nullable=True),
        sa.Column("steps", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(20), nullable=True),
        sa.Column("version", sa.Integer(), nullable=True),
        sa.Column("approved_version", sa.Integer(), nullable=True),
        sa.Column("approvals_created", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.Float(), nullable=True),
        sa.Column("updated_at", sa.Float(), nullable=True),
        sa.Column("completed_at", sa.Float(), nullable=True),
    )
    op.create_index("ix_plans_conversation_id", "plans", ["conversation_id"])
    op.create_table(
        "approvals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("conversation_id", sa.String(36), nullable=True),
        sa.Column("message_id", sa.String(36), nullable=True),
        sa.Column("plan_id", sa.String(36), nullable=True),
        sa.Column("task_id", sa.String(36), nullable=True),
        sa.Column("operation", sa.String(40), nullable=False),
        sa.Column("summary", sa.String(255), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("risk", sa.String(10), nullable=True),
        sa.Column("status", sa.String(20), nullable=True),
        sa.Column("created_at", sa.Float(), nullable=True),
        sa.Column("expires_at", sa.Float(), nullable=True),
        sa.Column("consumed_at", sa.Float(), nullable=True),
    )
    op.create_index("ix_approvals_conversation_id", "approvals", ["conversation_id"])
    op.create_table(
        "change_diffs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("task_id", sa.String(36), nullable=False),
        sa.Column("conversation_id", sa.String(36), nullable=True),
        sa.Column("message_id", sa.String(36), nullable=True),
        sa.Column("base_ref", sa.String(255), nullable=True),
        sa.Column("result_ref", sa.String(255), nullable=True),
        sa.Column("files", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(20), nullable=True),
        sa.Column("created_at", sa.Float(), nullable=True),
        sa.Column("updated_at", sa.Float(), nullable=True),
    )
    op.create_index("ix_change_diffs_task_id", "change_diffs", ["task_id"])
    op.add_column("tasks", sa.Column("requested_provider", sa.String(20), nullable=True))
    op.add_column("tasks", sa.Column("execution_mode", sa.String(20), nullable=True))
    op.add_column("tasks", sa.Column("plan_id", sa.String(36), nullable=True))
    op.add_column("tasks", sa.Column("recovery_state", sa.String(24), nullable=True))
    op.add_column("tasks", sa.Column("recovery_request_id", sa.String(80), nullable=True))


def downgrade() -> None:
    op.drop_column("tasks", "recovery_request_id")
    op.drop_column("tasks", "recovery_state")
    op.drop_column("tasks", "plan_id")
    op.drop_column("tasks", "execution_mode")
    op.drop_column("tasks", "requested_provider")
    op.drop_index("ix_change_diffs_task_id", table_name="change_diffs")
    op.drop_table("change_diffs")
    op.drop_index("ix_approvals_conversation_id", table_name="approvals")
    op.drop_table("approvals")
    op.drop_index("ix_plans_conversation_id", table_name="plans")
    op.drop_table("plans")
    op.drop_index("ix_project_memory_project_id", table_name="project_memory")
    op.drop_table("project_memory")
