"""create brand_config table

Revision ID: 0006_brand_config
Revises: 0005_idempotency_keys
Create Date: 2026-12-22 00:45:05.000000

"""
from alembic import op
import sqlalchemy as sa

revision = "0006_brand_config"
down_revision = "0005_idempotency_keys"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "brand_config",
        sa.Column("brand_id", sa.String(), nullable=False),
        sa.Column("tone", sa.String(), nullable=False, server_default="neutral"),
        sa.Column("allowed_actions", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("languages", sa.JSON(), nullable=False, server_default="[]"),
        sa.PrimaryKeyConstraint("brand_id"),
    )


def downgrade() -> None:
    op.drop_table("brand_config")
