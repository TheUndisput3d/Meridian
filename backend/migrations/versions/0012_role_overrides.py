"""role_overrides: the owner's per-role model choices

Revision ID: 0012
Revises: 0011
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "role_overrides",
        sa.Column("mode_id", sa.String(64), primary_key=True),
        sa.Column("role", sa.String(32), primary_key=True),
        sa.Column("model_id", sa.String(200), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("role_overrides")
