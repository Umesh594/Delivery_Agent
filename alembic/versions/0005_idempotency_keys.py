"""create idempotency_keys table

Revision ID: 0005_idempotency_keys
Revises: 0004_timeline_events
Create Date: 2026-12-22 00:45:04.000000

"""
from alembic import op
import sqlalchemy as sa

revision = "0005_idempotency_keys"
down_revision = "0004_timeline_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "idempotency_keys",
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("operation_type", sa.String(), nullable=False),
        sa.Column("shipment_awb", sa.String(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(), nullable=False, server_default="pending"),
        sa.PrimaryKeyConstraint("key"),
    )


def downgrade() -> None:
    op.drop_table("idempotency_keys")
