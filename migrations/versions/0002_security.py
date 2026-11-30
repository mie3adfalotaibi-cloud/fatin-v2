"""Security hardening: idle sessions, per-source login limits, append-only audit log.

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

NEW_COLUMNS = {
    "sessions": [sa.Column("last_seen", sa.Float()), sa.Column("ip", sa.String(64))],
    "audit_log": [sa.Column("subject", sa.String(64)), sa.Column("ip", sa.String(64))],
}


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for table, cols in NEW_COLUMNS.items():
        have = {c["name"] for c in insp.get_columns(table)}
        for col in cols:
            if col.name not in have:            # databases created by 0001 after the schema grew already have them
                with op.batch_alter_table(table) as b:
                    b.add_column(col)
    idx = {i["name"] for i in insp.get_indexes("audit_log")}
    for name, col in (("ix_audit_log_subject", "subject"), ("ix_audit_log_ip", "ip")):
        if name not in idx:
            op.create_index(name, "audit_log", [col])
    # the audit trail can be added to, never edited or deleted — not even by the application
    if bind.dialect.name == "sqlite":
        op.execute("CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log "
                   "BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END")
        op.execute("CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log "
                   "BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END")
    else:
        op.execute("CREATE OR REPLACE FUNCTION fatin_audit_append_only() RETURNS trigger AS $$ "
                   "BEGIN RAISE EXCEPTION 'audit_log is append-only'; END; $$ LANGUAGE plpgsql")
        op.execute("DROP TRIGGER IF EXISTS audit_log_append_only ON audit_log")
        op.execute("CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE ON audit_log "
                   "FOR EACH ROW EXECUTE FUNCTION fatin_audit_append_only()")


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS audit_log_no_update")
        op.execute("DROP TRIGGER IF EXISTS audit_log_no_delete")
    else:
        op.execute("DROP TRIGGER IF EXISTS audit_log_append_only ON audit_log")
        op.execute("DROP FUNCTION IF EXISTS fatin_audit_append_only()")
