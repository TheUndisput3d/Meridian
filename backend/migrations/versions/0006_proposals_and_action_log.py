"""proposals and action_log

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB()


def _ts(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=None if nullable else sa.func.now(),
    )


def upgrade() -> None:
    op.create_table(
        "proposals",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("conversation_id", UUID, sa.ForeignKey("conversations.id", ondelete="SET NULL")),
        sa.Column("run_id", UUID),
        sa.Column("agent", sa.String(32), nullable=False),
        sa.Column("server", sa.String(64), nullable=False),
        sa.Column("tool", sa.String(128), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("arguments", JSONB, nullable=False),
        sa.Column("arguments_hash", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("context", JSONB, nullable=False, server_default="{}"),
        sa.Column("untrusted_origin", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("origin_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("result", JSONB),
        sa.Column("error", sa.Text()),
        _ts("decided_at"),
        _ts("executed_at"),
        _ts("updated_at", nullable=False),
        _ts("created_at", nullable=False),
        sa.CheckConstraint(
            "status IN ('pending','approved','executing','succeeded','failed','unknown',"
            "'rejected','expired')",
            name="ck_proposals_status",
        ),
    )
    op.create_index("ix_proposals_conversation_id", "proposals", ["conversation_id"])
    op.create_index("ix_proposals_status_created", "proposals", ["status", "created_at"])
    op.create_table(
        "action_log",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("proposal_id", UUID, sa.ForeignKey("proposals.id", ondelete="SET NULL")),
        sa.Column("conversation_id", UUID),
        sa.Column("server", sa.String(64), nullable=False),
        sa.Column("tool", sa.String(128), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("detail", JSONB, nullable=False, server_default="{}"),
        sa.Column("approved", sa.Boolean(), nullable=False),
        _ts("created_at", nullable=False),
    )
    op.create_index("ix_action_log_created_at", "action_log", ["created_at"])


def downgrade() -> None:
    op.drop_table("action_log")
    op.drop_table("proposals")
