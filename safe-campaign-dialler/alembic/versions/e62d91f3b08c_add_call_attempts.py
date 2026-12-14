"""Add durable call attempts and queue indexes.

Revision ID: e62d91f3b08c
Revises: d51c7a0e42b9
"""

from alembic import op
import sqlalchemy as sa


revision = "e62d91f3b08c"
down_revision = "d51c7a0e42b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "call_attempts",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("lead_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("reserved_seconds", sa.Integer(), nullable=False),
        sa.Column("charged_seconds", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.CheckConstraint("reserved_seconds > 0", name="ck_attempt_reserved_positive"),
        sa.CheckConstraint("charged_seconds >= 0", name="ck_attempt_charged_nonnegative"),
        sa.ForeignKeyConstraint(["workspace_id"], ["dialler.workspaces.id"]),
        sa.ForeignKeyConstraint(["lead_id"], ["dialler.leads.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("lead_id", "attempt_number", name="uq_attempt_lead_number"),
        schema="dialler",
    )
    op.create_index("ix_attempts_workspace_status", "call_attempts", ["workspace_id", "status"], schema="dialler")
    op.create_index("ix_attempts_lead", "call_attempts", ["lead_id"], schema="dialler")
    op.create_index("ix_attempts_unresolved", "call_attempts", ["status", "id"], schema="dialler")
    op.create_index("ix_leads_due", "leads", ["status", "next_attempt_at", "id"], schema="dialler")
    op.create_index("ix_campaigns_status_id", "campaigns", ["status", "id"], schema="dialler")


def downgrade() -> None:
    op.drop_index("ix_campaigns_status_id", table_name="campaigns", schema="dialler")
    op.drop_index("ix_leads_due", table_name="leads", schema="dialler")
    op.drop_index("ix_attempts_lead", table_name="call_attempts", schema="dialler")
    op.drop_index("ix_attempts_unresolved", table_name="call_attempts", schema="dialler")
    op.drop_index("ix_attempts_workspace_status", table_name="call_attempts", schema="dialler")
    op.drop_table("call_attempts", schema="dialler")
