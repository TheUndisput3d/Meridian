"""transcript: what the agents did in each turn, the conversation summary, event messages

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

OLD_STATUSES = "'pending','approved','executing','succeeded','failed','unknown','rejected','expired'"


def upgrade() -> None:
    op.create_table(
        "transcript_entries",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column(
            "conversation_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("run_id", postgresql.UUID(as_uuid=True)),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("agent", sa.String(32), nullable=False, server_default=""),
        sa.Column("data", postgresql.JSONB, nullable=False, server_default="{}"),
        # The entry as plain text, for search_conversation.
        sa.Column("text", sa.Text, nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('user','assistant','tools','event')", name="ck_transcript_kind"),
    )
    op.create_index("ix_transcript_conversation", "transcript_entries", ["conversation_id", "id"])
    op.execute(
        "CREATE INDEX ix_transcript_search ON transcript_entries USING gin (to_tsvector('english', text))"
    )
    # Conversations from before this migration keep their history: what was said becomes transcript
    # entries (their tool calls were never stored, so those turns have no record of the work).
    # A user message and its answer share the run id, which is what groups them into a turn.
    op.execute(
        """
        INSERT INTO transcript_entries (conversation_id, run_id, kind, agent, data, text, created_at)
        SELECT m.conversation_id,
               COALESCE(m.run_id, m.id),
               m.role,
               CASE WHEN m.role = 'assistant' THEN 'front' ELSE '' END,
               CASE WHEN m.role = 'assistant'
                    THEN jsonb_build_object('text', m.content, 'calls', '[]'::jsonb)
                    ELSE jsonb_build_object('text', m.content) END,
               m.content,
               m.created_at
        FROM messages m
        WHERE m.content <> ''
          AND (m.role = 'user'
               OR (m.role = 'assistant'
                   AND m.run_id IN (SELECT u.run_id FROM messages u WHERE u.role = 'user')))
        ORDER BY m.created_at, m.id
        """
    )
    op.add_column("conversations", sa.Column("summary", sa.Text, nullable=False, server_default=""))
    op.add_column("conversations", sa.Column("summary_upto", sa.BigInteger))

    op.drop_constraint("ck_messages_role", "messages", type_="check")
    op.create_check_constraint("ck_messages_role", "messages", "role IN ('user','assistant','event')")
    op.drop_constraint("ck_proposals_status", "proposals", type_="check")
    op.create_check_constraint("ck_proposals_status", "proposals", f"status IN ({OLD_STATUSES},'replaced')")


def downgrade() -> None:
    op.execute("UPDATE proposals SET status = 'rejected' WHERE status = 'replaced'")
    op.drop_constraint("ck_proposals_status", "proposals", type_="check")
    op.create_check_constraint("ck_proposals_status", "proposals", f"status IN ({OLD_STATUSES})")
    op.execute("DELETE FROM messages WHERE role = 'event'")
    op.drop_constraint("ck_messages_role", "messages", type_="check")
    op.create_check_constraint("ck_messages_role", "messages", "role IN ('user','assistant')")
    op.drop_column("conversations", "summary_upto")
    op.drop_column("conversations", "summary")
    op.drop_index("ix_transcript_search", table_name="transcript_entries")
    op.drop_index("ix_transcript_conversation", table_name="transcript_entries")
    op.drop_table("transcript_entries")
