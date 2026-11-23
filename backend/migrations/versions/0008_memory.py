"""profile, contact_aliases and facts

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def _created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    # Trigram similarity for fuzzy recall ("landlord" finds "my landlord"); trusted, no superuser needed.
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_table(
        "profile",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False, server_default=""),
        sa.Column("timezone", sa.String(64), nullable=False, server_default=""),
        sa.Column("working_start", sa.String(5), nullable=False, server_default="09:00"),
        sa.Column("working_end", sa.String(5), nullable=False, server_default="17:30"),
        sa.Column("meeting_minutes", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("signature", sa.String(500), nullable=False, server_default=""),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("id = 1", name="ck_profile_single_row"),
    )
    op.create_table(
        "contact_aliases",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("alias", sa.String(120), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False, server_default=""),
        sa.Column("email", sa.String(320), nullable=False),
        _created_at(),
    )
    op.create_table(
        "facts",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False, server_default="owner"),
        _created_at(),
    )
    op.execute("CREATE INDEX ix_facts_text_trgm ON facts USING gin (text gin_trgm_ops)")
    op.execute("CREATE INDEX ix_contact_aliases_alias_trgm ON contact_aliases USING gin (alias gin_trgm_ops)")


def downgrade() -> None:
    op.drop_table("facts")
    op.drop_table("contact_aliases")
    op.drop_table("profile")
