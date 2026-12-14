"""Seed the two demo workspaces.

Revision ID: a7b4c2d91e08
Revises: 9d39d39484ad
"""

from alembic import op


revision = "a7b4c2d91e08"
down_revision = "9d39d39484ad"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        INSERT INTO dialler.workspaces (id, available_seconds, call_cap)
        VALUES
            ('00000000-0000-4000-8000-000000000001', 3600, 2),
            ('00000000-0000-4000-8000-000000000002', 3600, 2)
        ON CONFLICT (id) DO NOTHING
    """)


def downgrade() -> None:
    op.execute("""
        DELETE FROM dialler.workspaces
        WHERE id IN (
            '00000000-0000-4000-8000-000000000001',
            '00000000-0000-4000-8000-000000000002'
        )
        AND NOT EXISTS (
            SELECT 1 FROM dialler.campaigns
            WHERE campaigns.workspace_id = workspaces.id
        )
    """)
