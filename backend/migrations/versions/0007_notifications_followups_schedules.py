"""notifications, followups and schedule_runs

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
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
        "notifications",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("link", sa.String(300), nullable=False, server_default=""),
        _ts("read_at"),
        _ts("created_at", nullable=False),
    )
    op.create_index("ix_notifications_created_at", "notifications", ["created_at"])

    op.create_table(
        "followups",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("proposal_id", UUID, sa.ForeignKey("proposals.id", ondelete="SET NULL")),
        sa.Column("conversation_id", UUID, sa.ForeignKey("conversations.id", ondelete="SET NULL")),
        sa.Column("thread_id", sa.String(128), nullable=False),
        sa.Column("sent_message_id", sa.String(128), nullable=False),
        sa.Column("recipients", JSONB, nullable=False, server_default="[]"),
        sa.Column("subject", sa.String(300), nullable=False, server_default=""),
        sa.Column("slots", JSONB, nullable=False, server_default="[]"),
        sa.Column("meeting", JSONB, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(16), nullable=False, server_default="watching"),
        sa.Column("reply", JSONB),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        _ts("checked_at"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        _ts("created_at", nullable=False),
        sa.CheckConstraint(
            "status IN ('watching','replied','expired','cancelled')", name="ck_followups_status"
        ),
    )
    op.create_index("ix_followups_status", "followups", ["status"])

    op.create_table(
        "schedule_runs",
        sa.Column("name", sa.String(64), primary_key=True),
        sa.Column("period", sa.String(32), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("schedule_runs")
    op.drop_index("ix_followups_status", table_name="followups")
    op.drop_table("followups")
    op.drop_index("ix_notifications_created_at", table_name="notifications")
    op.drop_table("notifications")
