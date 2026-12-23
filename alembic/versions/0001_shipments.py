"""create shipments table

Revision ID: 0001_shipments
Revises:
Create Date: 2026-12-22 00:45:00.000000

"""
from alembic import op
import sqlalchemy as sa

revision = "0001_shipments"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "shipments",
        sa.Column("awb", sa.String(), nullable=False),
        sa.Column("tms_api_key", sa.String(), nullable=False),
        sa.Column("ndr_reason", sa.String(), nullable=False),
        sa.Column("locale", sa.String(), nullable=False, server_default="en"),
        sa.Column("status", sa.String(), nullable=False, server_default="open"),
        sa.PrimaryKeyConstraint("awb"),
    )


def downgrade() -> None:
    op.drop_table("shipments")
