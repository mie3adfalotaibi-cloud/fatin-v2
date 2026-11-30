"""Forms: departments, the forms each one owns (the file is kept in the database), and a log of downloads.

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    have = set(sa.inspect(op.get_bind()).get_table_names())
    if "form_departments" not in have:
        op.create_table("form_departments",
                        sa.Column("id", sa.Integer, primary_key=True),
                        sa.Column("name", sa.String(200), nullable=False, unique=True),
                        sa.Column("position", sa.Integer, nullable=False, server_default="0"),
                        sa.Column("active", sa.Integer, nullable=False, server_default="1"),
                        sa.Column("created", sa.Float, nullable=False))
    if "forms" not in have:
        op.create_table("forms",
                        sa.Column("id", sa.Integer, primary_key=True),
                        sa.Column("department_id", sa.Integer, sa.ForeignKey("form_departments.id"), nullable=False),
                        sa.Column("title", sa.String(200), nullable=False),
                        sa.Column("description", sa.String(1000)),
                        sa.Column("keywords", sa.String(500)),
                        sa.Column("filename", sa.String(200), nullable=False),
                        sa.Column("ext", sa.String(8), nullable=False),
                        sa.Column("size", sa.Integer, nullable=False),
                        sa.Column("sha256", sa.String(64), nullable=False),
                        sa.Column("content", sa.LargeBinary, nullable=False),
                        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
                        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
                        sa.Column("created", sa.Float, nullable=False),
                        sa.Column("updated", sa.Float, nullable=False),
                        sa.Column("updated_by", sa.Integer))
        op.create_index("ix_forms_department_id", "forms", ["department_id"])
    if "form_downloads" not in have:
        op.create_table("form_downloads",
                        sa.Column("id", sa.Integer, primary_key=True),
                        sa.Column("form_id", sa.Integer, nullable=False),
                        sa.Column("user_id", sa.Integer, nullable=False),
                        sa.Column("created", sa.Float, nullable=False))
        op.create_index("ix_form_downloads_form_id", "form_downloads", ["form_id"])
        op.create_index("ix_form_downloads_created", "form_downloads", ["created"])


def downgrade():
    op.drop_table("form_downloads")
    op.drop_table("forms")
    op.drop_table("form_departments")
