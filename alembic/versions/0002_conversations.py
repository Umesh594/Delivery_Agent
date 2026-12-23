"""create conversations table

Revision ID: 0002_conversations
Revises: 0001_shipments
Create Date: 2026-12-22 00:45:01.000000

"""
from alembic import op
import sqlalchemy as sa

revision = "0002_conversations"
down_revision = "0001_shipments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("shipment_awb", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="open"),
        sa.Column("actor_mode", sa.String(), nullable=False, server_default="agent"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["shipment_awb"], ["shipments.awb"]),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("conversations")
