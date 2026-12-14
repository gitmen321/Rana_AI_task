"""Add workspace do-not-call entries.

Revision ID: d51c7a0e42b9
Revises: c40b8f6d2a13
"""

from alembic import op
import sqlalchemy as sa
from uuid import UUID


revision = "d51c7a0e42b9"
down_revision = "c40b8f6d2a13"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "do_not_call",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("phone_normalized", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["dialler.workspaces.id"]),
        sa.PrimaryKeyConstraint("workspace_id", "phone_normalized"),
        schema="dialler",
    )
    op.bulk_insert(
        sa.table(
            "do_not_call",
            sa.column("workspace_id", sa.Uuid()),
            sa.column("phone_normalized", sa.Text()),
            schema="dialler",
        ),
        [
            {"workspace_id": UUID("00000000-0000-4000-8000-000000000001"), "phone_normalized": "+12025550199"},
            {"workspace_id": UUID("00000000-0000-4000-8000-000000000002"), "phone_normalized": "+12025550198"},
        ],
    )


def downgrade() -> None:
    op.drop_table("do_not_call", schema="dialler")
