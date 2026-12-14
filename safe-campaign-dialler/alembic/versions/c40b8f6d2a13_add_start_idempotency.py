"""Add stored Start responses and unique workspace keys.

Revision ID: c40b8f6d2a13
Revises: a7b4c2d91e08
"""

from alembic import op
import sqlalchemy as sa


revision = "c40b8f6d2a13"
down_revision = "a7b4c2d91e08"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "idempotency_keys",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("request_key", sa.Text(), nullable=False),
        sa.Column("campaign_id", sa.Uuid(), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=False),
        sa.Column("response_body", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["dialler.workspaces.id"]),
        sa.ForeignKeyConstraint(["campaign_id"], ["dialler.campaigns.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "request_key", name="uq_idempotency_workspace_key"),
        schema="dialler",
    )


def downgrade() -> None:
    op.drop_table("idempotency_keys", schema="dialler")
