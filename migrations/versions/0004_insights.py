"""What employees ask, by who they are: the employee's category and department (filled from the portal), and
calculator use (which calculator and when, never the inputs).

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    have = {c["name"] for c in insp.get_columns("users")}
    for col in (sa.Column("category", sa.String(16)), sa.Column("department", sa.String(200))):
        if col.name not in have:
            with op.batch_alter_table("users") as b:
                b.add_column(col)
    if "calc_uses" not in insp.get_table_names():
        op.create_table("calc_uses",
                        sa.Column("id", sa.Integer, primary_key=True),
                        sa.Column("calc", sa.String(32), nullable=False),
                        sa.Column("user_id", sa.Integer, nullable=False),
                        sa.Column("created", sa.Float, nullable=False))
        op.create_index("ix_calc_uses_created", "calc_uses", ["created"])


def downgrade():
    op.drop_table("calc_uses")
    with op.batch_alter_table("users") as b:
        b.drop_column("department")
        b.drop_column("category")
