"""Database schema (SQLAlchemy Core). The same tables run on SQLite (pilot) and PostgreSQL (production).
Changes to this file need a new Alembic revision in migrations/versions/."""
from sqlalchemy import Column, Float, ForeignKey, Index, Integer, LargeBinary, MetaData, String, Table, Text, UniqueConstraint

metadata = MetaData()

users = Table(
    "users", metadata,
    Column("id", Integer, primary_key=True),
    Column("username", String(64), nullable=False, unique=True),
    Column("display_name", String(200), nullable=False),
    Column("pw_hash", String(200), nullable=False),          # 'external' for directory accounts
    Column("role", String(16), nullable=False),               # user | editor | admin
    Column("failed", Integer, nullable=False, server_default="0"),
    Column("locked_until", Float, nullable=False, server_default="0"),
    Column("active", Integer, nullable=False, server_default="1"),
    Column("created", Float, nullable=False),
    Column("category", String(16)),          # officer | individual | civilian, from the portal (migration 0004)
    Column("department", String(200)),       # the employee's department, from the portal (migration 0004)
)

sessions = Table(
    "sessions", metadata,
    Column("token_hash", String(64), primary_key=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("expires", Float, nullable=False),
    Column("created", Float, nullable=False),
    Column("last_seen", Float),            # idle timeout (migration 0002)
    Column("ip", String(64)),
)

conversations = Table(
    "conversations", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", Integer, ForeignKey("users.id"), nullable=False, index=True),
    Column("created", Float, nullable=False, index=True),
)

messages = Table(
    "messages", metadata,
    Column("id", Integer, primary_key=True),
    Column("conversation_id", Integer, ForeignKey("conversations.id"), nullable=False, index=True),
    Column("role", String(8), nullable=False),               # user | bot
    Column("text", Text, nullable=False),
    Column("kind", String(24)),                              # answer | clarify_system | clarify_question | not_found
    Column("system", String(200)),
    Column("kb_ids", Text),                                  # JSON list of entries the answer used
    Column("model", String(100)),
    Column("grounded", Integer),
    Column("latency_ms", Integer),
    Column("cover", Float),
    Column("sem_sim", Float),
    Column("used_query", Text),
    Column("created", Float, nullable=False),
    Index("ix_messages_created_kind", "created", "kind"),
)

answer_ratings = Table(
    "answer_ratings", metadata,
    Column("message_id", Integer, ForeignKey("messages.id"), primary_key=True),
    Column("user_id", Integer, nullable=False),
    Column("value", String(8), nullable=False),              # up | down
    Column("reason", String(64)),
    Column("created", Float, nullable=False, index=True),
)

session_ratings = Table(
    "session_ratings", metadata,
    Column("conversation_id", Integer, ForeignKey("conversations.id"), primary_key=True),
    Column("user_id", Integer, nullable=False),
    Column("score", Integer, nullable=False),
    Column("comment", Text),
    Column("created", Float, nullable=False),
)

audit_log = Table(
    "audit_log", metadata,
    Column("id", Integer, primary_key=True),
    Column("at", Float, nullable=False, index=True),
    Column("user_id", Integer),
    Column("action", String(64), nullable=False),
    Column("detail", Text),
    Column("subject", String(64), index=True),   # the account an event is about (e.g. a failed login)
    Column("ip", String(64), index=True),        # where the request came from (migration 0002)
)

rating_archive = Table(
    "rating_archive", metadata,
    Column("id", Integer, primary_key=True),
    Column("question", Text), Column("answer", Text), Column("system", String(200)), Column("kb_ids", Text),
    Column("value", String(8)), Column("reason", String(64)), Column("created", Float),
)

systems = Table(
    "systems", metadata,
    Column("name", String(200), primary_key=True),
    Column("position", Integer, nullable=False),
    Column("description", Text, nullable=False, server_default=""),
)

kb_entries = Table(
    "kb_entries", metadata,
    Column("id", String(16), primary_key=True),
    Column("system", String(200), ForeignKey("systems.name"), nullable=False),
    Column("topic", String(200), nullable=False, server_default=""),
    Column("article", Integer),
    Column("question", Text, nullable=False),
    Column("answer", Text, nullable=False),
    Column("flags", Text, nullable=False, server_default="[]"),
    Column("variants", Text, nullable=False, server_default="[]"),           # other wordings of the question
    Column("status", String(12), nullable=False, server_default="active"),   # active | disabled | deleted
    Column("source", String(12), nullable=False, server_default="import"),   # import | admin | correction
    Column("effective_date", String(10)),
    Column("version", Integer, nullable=False, server_default="1"),
    Column("updated", Float, nullable=False),
    Column("updated_by", Integer),
    Index("ix_kb_system_status", "system", "status"),
)

kb_history = Table(
    "kb_history", metadata,
    Column("id", Integer, primary_key=True),
    Column("entry_id", String(16), nullable=False, index=True),
    Column("version", Integer, nullable=False),
    Column("snapshot", Text, nullable=False),
    Column("changed_by", Integer),
    Column("changed_at", Float, nullable=False),
    Column("note", Text),
)

suggestions = Table(
    "suggestions", metadata,
    Column("system", String(200), primary_key=True),
    Column("position", Integer, primary_key=True),
    Column("entry_id", String(16), nullable=False),
    Column("source", String(8), nullable=False, server_default="auto"),
)

app_settings = Table(
    "app_settings", metadata,
    Column("key", String(64), primary_key=True),
    Column("value", Text, nullable=False),
    Column("updated", Float, nullable=False),
)

review_items = Table(
    "review_items", metadata,
    Column("id", Integer, primary_key=True),
    Column("kind", String(8), nullable=False),               # rating | gap
    Column("message_id", Integer, ForeignKey("messages.id"), nullable=False),
    Column("status", String(10), nullable=False, server_default="open"),
    Column("resolution", Text),
    Column("entry_id", String(16)),
    Column("resolved_by", Integer),
    Column("resolved_at", Float),
    UniqueConstraint("message_id", name="uq_review_message"),
    Index("ix_review_kind_status", "kind", "status"),
)

eval_cases = Table(
    "eval_cases", metadata,
    Column("id", Integer, primary_key=True),
    Column("type", String(12), nullable=False),
    Column("question", Text, nullable=False),
    Column("prev", Text),
    Column("gold_answer", Text),
    Column("gold_entry_id", String(16)),
    Column("system", String(200)),
    Column("source", String(12), nullable=False, server_default="seed"),
    Column("created", Float, nullable=False),
)

eval_runs = Table(
    "eval_runs", metadata,
    Column("id", Integer, primary_key=True),
    Column("at", Float, nullable=False),
    Column("metrics", Text, nullable=False),
    Column("failures", Text, nullable=False),
    Column("settings", Text, nullable=False),
    Column("kb_version", Integer),
    Column("by_user", Integer),
)


# one row per calculator run: which calculator, by whom, when — never the inputs (migration 0004)
calc_uses = Table(
    "calc_uses", metadata,
    Column("id", Integer, primary_key=True),
    Column("calc", String(32), nullable=False),
    Column("user_id", Integer, nullable=False),
    Column("created", Float, nullable=False, index=True),
)


# forms employees can download, grouped by the department that owns them; added from the dashboard (migration 0005)
form_departments = Table(
    "form_departments", metadata,
    Column("id", Integer, primary_key=True),
    Column("name", String(200), nullable=False, unique=True),
    Column("position", Integer, nullable=False, server_default="0"),
    Column("active", Integer, nullable=False, server_default="1"),
    Column("created", Float, nullable=False),
)

forms = Table(
    "forms", metadata,
    Column("id", Integer, primary_key=True),
    Column("department_id", Integer, ForeignKey("form_departments.id"), nullable=False, index=True),
    Column("title", String(200), nullable=False),
    Column("description", String(1000)),
    Column("keywords", String(500)),
    Column("filename", String(200), nullable=False),     # the name the employee downloads it under
    Column("ext", String(8), nullable=False),
    Column("size", Integer, nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("content", LargeBinary, nullable=False),      # kept in the database so every server serves the same file
    Column("status", String(16), nullable=False, server_default="active"),   # active | hidden
    Column("version", Integer, nullable=False, server_default="1"),
    Column("created", Float, nullable=False),
    Column("updated", Float, nullable=False),
    Column("updated_by", Integer),
)

form_downloads = Table(
    "form_downloads", metadata,
    Column("id", Integer, primary_key=True),
    Column("form_id", Integer, nullable=False, index=True),
    Column("user_id", Integer, nullable=False),
    Column("created", Float, nullable=False, index=True),
)
