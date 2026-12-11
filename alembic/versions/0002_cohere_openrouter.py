"""cohere coordinator and openrouter executor support

Revision ID: 0002_cohere_openrouter
Revises: 0001_initial
Create Date: 2026-02-14
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_cohere_openrouter"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("recommended_model", sa.String(length=255), nullable=True))
    op.create_table(
        "provider_cooldowns",
        sa.Column("executor", sa.String(length=20), nullable=False),
        sa.Column("until", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("executor"),
    )


def downgrade() -> None:
    op.drop_table("provider_cooldowns")
    op.drop_column("tasks", "recommended_model")
