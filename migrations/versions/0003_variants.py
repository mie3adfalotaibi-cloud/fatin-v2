"""Knowledge base: other wordings of an entry's question (merged paraphrases), searched with it.

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("kb_entries")}
    if "variants" not in have:
        with op.batch_alter_table("kb_entries") as b:
            b.add_column(sa.Column("variants", sa.Text(), nullable=False, server_default="[]"))


def downgrade():
    with op.batch_alter_table("kb_entries") as b:
        b.drop_column("variants")
