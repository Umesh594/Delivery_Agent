"""create timeline_events table

Revision ID: 0004_timeline_events
Revises: 0003_messages
Create Date: 2026-12-22 00:45:03.000000

"""
from alembic import op
import sqlalchemy as sa

revision = "0004_timeline_events"
down_revision = "0003_messages"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "timeline_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("shipment_awb", sa.String(), nullable=False),
        sa.Column("event_type", sa.String(), nullable=False),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("idempotency_key", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["shipment_awb"], ["shipments.awb"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_timeline_events_shipment_awb", "timeline_events", ["shipment_awb"])


def downgrade() -> None:
    op.drop_index("ix_timeline_events_shipment_awb", table_name="timeline_events")
    op.drop_table("timeline_events")
