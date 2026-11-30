"""Persistence layer (SQLAlchemy Core). Works on SQLite for a pilot and PostgreSQL for production.

Everything a worker process needs to share with the others lives here: sessions, conversations,
ratings and review queues, the knowledge base with its edit history, runtime settings, evaluation.
"""
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError

LOCK_AFTER, LOCK_SECONDS = 5, 15 * 60
security_log = logging.getLogger("fatin.security")


CATEGORIES = ("officer", "individual", "civilian")


class KbConflict(ValueError):
    """Optimistic locking: the entry changed since the editor opened it."""


REASONS = ("غير صحيحة", "ناقصة", "غير واضحة", "ليست ما أقصده")
ROLES = ("user", "editor", "admin")      # editor: knowledge base and reviews; admin: also users and settings
VISITOR = "visitor"                      # an anonymous portal visitor: the chat only, never a staff role


def rank(role: str) -> int:
    """Visitors rank below every staff role; an unknown role ranks lowest."""
    return ROLES.index(role) if role in ROLES else -1
ROOT = Path(__file__).resolve().parent.parent


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, salt, dk = stored.split("$")
        test = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(test.hex(), dk)
    except ValueError:
        return False


COMMON = {"password", "p@ssw0rd", "qwerty", "123456", "admin", "fatin", "welcome"}


def password_problem(pw: str, username: str = "") -> str | None:
    """Local accounts only (directory accounts follow the directory's policy)."""
    if len(pw) < 12:
        return "كلمة المرور يجب ألا تقل عن 12 حرفاً"
    if not (any(ch.isalpha() for ch in pw) and any(ch.isdigit() for ch in pw)):
        return "كلمة المرور يجب أن تجمع بين الحروف والأرقام"
    low = pw.lower()
    if username and username.lower() in low:
        return "كلمة المرور يجب ألا تحتوي اسم المستخدم"
    if any(w in low for w in COMMON):
        return "كلمة المرور سهلة التخمين"
    return None


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class _Conn:
    """Thin helper over a SQLAlchemy connection: named parameters, rows as dicts."""

    def __init__(self, c):
        self.c = c

    def x(self, sql: str, **p):
        return self.c.execute(text(sql), p)

    def one(self, sql: str, **p) -> dict | None:
        r = self.x(sql, **p).mappings().first()
        return dict(r) if r else None

    def all(self, sql: str, **p) -> list[dict]:
        return [dict(r) for r in self.x(sql, **p).mappings()]

    def val(self, sql: str, **p):
        return self.x(sql, **p).scalar()


class Store:
    def __init__(self, url: str | Path, tz_offset_seconds: int = 3 * 3600, migrate: bool = True):
        if isinstance(url, Path):
            url.parent.mkdir(parents=True, exist_ok=True)
            url = f"sqlite:///{url}"
        self.url = url
        self.tz = tz_offset_seconds
        self.sqlite = url.startswith("sqlite")
        kw = {"pool_pre_ping": True}
        if not self.sqlite:
            kw.update(pool_size=10, max_overflow=20, pool_recycle=1800)
        self.engine = create_engine(url, **kw)
        if self.sqlite:
            @event.listens_for(self.engine, "connect")
            def _pragmas(dbapi_conn, _):
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA foreign_keys=ON")
                cur.execute("PRAGMA busy_timeout=15000")
                cur.close()
        if migrate:
            self.migrate()

    @contextmanager
    def conn(self):
        with self.engine.begin() as c:
            yield _Conn(c)

    def migrate(self):
        from alembic import command
        from alembic.config import Config
        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(ROOT / "migrations"))
        cfg.set_main_option("sqlalchemy.url", self.url.replace("%", "%%"))
        command.upgrade(cfg, "head")

    def _day(self, col: str) -> str:
        """SQL for the local calendar day of an epoch column (dashboard buckets)."""
        if self.sqlite:
            return f"date({col} + :tz, 'unixepoch')"
        return f"to_char(to_timestamp({col} + :tz) AT TIME ZONE 'UTC', 'YYYY-MM-DD')"

    def ping(self) -> bool:
        try:
            with self.conn() as c:
                return c.val("SELECT 1") == 1
        except Exception:
            return False

    # ------------------------------------------------------------------ audit
    def audit(self, user_id, action: str, detail: dict | None = None, subject: str | None = None, ip: str | None = None):
        """Append-only (enforced by database triggers) and mirrored as one JSON line per event on the
        `fatin.security` logger, for the organisation's SIEM."""
        now = time.time()
        d = json.dumps(detail or {}, ensure_ascii=False)
        with self.conn() as c:
            c.x("INSERT INTO audit_log(at,user_id,action,detail,subject,ip) VALUES (:at,:u,:a,:d,:s,:ip)",
                at=now, u=user_id, a=action, d=d, s=(subject or None) and subject[:64], ip=ip)
        security_log.info(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "event": action,
                                      "user_id": user_id, "subject": subject, "ip": ip, "detail": detail or {}},
                                     ensure_ascii=False))

    def failed_logins(self, username: str, seconds: int = 900) -> int:
        with self.conn() as c:
            return c.val("SELECT COUNT(*) FROM audit_log WHERE action='login.failed' AND subject=:s AND at>:t",
                         s=username.strip().lower()[:64], t=time.time() - seconds)

    def failed_logins_from(self, ip: str | None, seconds: int = 900) -> int:
        if not ip:
            return 0
        with self.conn() as c:
            return c.val("SELECT COUNT(*) FROM audit_log WHERE action='login.failed' AND ip=:ip AND at>:t",
                         ip=ip, t=time.time() - seconds)

    def audit_entries(self, limit=200):
        with self.conn() as c:
            return c.all("SELECT a.at, a.action, a.detail, u.username FROM audit_log a LEFT JOIN users u ON u.id=a.user_id "
                         "ORDER BY a.id DESC LIMIT :n", n=limit)

    # ------------------------------------------------------------------ settings
    def get_settings(self) -> dict:
        with self.conn() as c:
            return {r["key"]: json.loads(r["value"]) for r in c.all("SELECT key, value FROM app_settings")}

    def _put_setting(self, c: _Conn, k, v):
        c.x("INSERT INTO app_settings(key,value,updated) VALUES (:k,:v,:t) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated=excluded.updated",
            k=k, v=json.dumps(v, ensure_ascii=False), t=time.time())

    def set_settings(self, values: dict, user_id=None):
        with self.conn() as c:
            for k, v in values.items():
                self._put_setting(c, k, v)
        self.audit(user_id, "settings.update", values)

    def kb_version(self) -> int:
        with self.conn() as c:
            v = c.val("SELECT value FROM app_settings WHERE key='kb_version'")
        return int(json.loads(v)) if v else 0

    def _bump_kb(self, c: _Conn):
        v = c.val("SELECT value FROM app_settings WHERE key='kb_version'")
        self._put_setting(c, "kb_version", (int(json.loads(v)) if v else 0) + 1)

    # ------------------------------------------------------------------ users and sessions
    def create_user(self, username: str, display_name: str, password: str, role: str = "user", by=None) -> int:
        if role not in ROLES:
            raise ValueError("دور غير معروف")
        problem = password_problem(password, username)
        if problem:
            raise ValueError(problem)
        uname = username.strip().lower()
        if not re.fullmatch(r"[a-z0-9._-]{2,64}", uname):
            raise ValueError("اسم المستخدم: حروف إنجليزية صغيرة وأرقام و . _ - فقط")
        try:
            with self.conn() as c:
                uid = c.val("INSERT INTO users(username,display_name,pw_hash,role,created) VALUES (:u,:d,:p,:r,:t) RETURNING id",
                            u=uname, d=display_name.strip() or uname, p=hash_password(password), r=role, t=time.time())
        except IntegrityError:
            raise ValueError("اسم المستخدم مستخدم من قبل")
        self.audit(by, "user.create", {"username": uname, "role": role})
        return uid

    def upsert_external_user(self, username: str, display_name: str, role: str | None,
                             category: str | None = None, department: str | None = None) -> dict:
        """Directory (LDAP / single sign-on) users: no local password. A role set from the dashboard is kept
        unless the directory grants a higher one. Category and department come from the portal when it sends them."""
        uname = username.strip().lower()
        category = category if category in CATEGORIES else None
        department = (department or "").strip()[:200] or None
        with self.conn() as c:
            row = c.one("SELECT id, role, active FROM users WHERE username=:u", u=uname)
            if row:
                new_role = row["role"]
                if role and rank(role) > rank(row["role"]):
                    new_role = role
                c.x("UPDATE users SET display_name=:d, role=:r, category=COALESCE(:c, category), department=COALESCE(:dp, department) "
                    "WHERE id=:i", d=display_name or uname, r=new_role, c=category, dp=department, i=row["id"])
                return {"id": row["id"], "active": row["active"]}
            uid = c.val("INSERT INTO users(username,display_name,pw_hash,role,created,category,department) "
                        "VALUES (:u,:d,'external',:r,:t,:c,:dp) RETURNING id",
                        u=uname, d=display_name or uname, r=role or "user", t=time.time(), c=category, dp=department)
        self.audit(None, "user.provision", {"username": uname, "role": role or "user"})
        return {"id": uid, "active": 1}

    def list_users(self):
        with self.conn() as c:
            return c.all(
                "SELECT u.id, u.username, u.display_name, u.role, u.active, u.created, "
                "CASE WHEN u.pw_hash='external' THEN 1 ELSE 0 END AS external, "
                "(SELECT MAX(v.created) FROM conversations v WHERE v.user_id=u.id) AS last_seen "
                "FROM users u WHERE u.role<>:v ORDER BY u.username", v=VISITOR)

    def create_visitor(self, days: int, ip: str | None = None) -> str:
        """An anonymous portal visitor: a session token and nothing that identifies the employee."""
        now = time.time()
        with self.conn() as c:
            uid = c.val("INSERT INTO users(username,display_name,pw_hash,role,created) VALUES (:u,'',:p,:r,:t) RETURNING id",
                        u="v-" + secrets.token_hex(10), p=VISITOR, r=VISITOR, t=now)
            token = secrets.token_urlsafe(32)
            c.x("INSERT INTO sessions(token_hash,user_id,expires,created,last_seen,ip) VALUES (:h,:u,:e,:c,:c,:ip)",
                h=_h(token), u=uid, e=now + days * 86400, c=now, ip=ip)
        return token

    def visitors_from(self, ip: str | None, seconds: int = 3600) -> int:
        if not ip:
            return 0
        with self.conn() as c:
            return c.val("SELECT COUNT(*) FROM sessions s JOIN users u ON u.id=s.user_id "
                         "WHERE u.role=:v AND s.ip=:ip AND s.created>:t", v=VISITOR, ip=ip, t=time.time() - seconds)

    def update_user(self, uid: int, by: int, role=None, active=None, password=None, display_name=None):
        fields: dict = {}
        if role is not None:
            if role not in ROLES:
                raise ValueError("دور غير معروف")
            fields["role"] = role
        if active is not None:
            fields["active"] = int(bool(active))
        if display_name:
            fields["display_name"] = display_name.strip()
        if password:
            problem = password_problem(password)
            if problem:
                raise ValueError(problem)
            fields.update(pw_hash=hash_password(password), failed=0, locked_until=0)
        if not fields:
            return
        sets = ", ".join(f"{k}=:{k}" for k in fields)          # keys come from the fixed set above
        with self.conn() as c:
            c.x(f"UPDATE users SET {sets} WHERE id=:uid", uid=uid, **fields)  # nosec B608
            if active is False or password:
                c.x("DELETE FROM sessions WHERE user_id=:u", u=uid)
        self.audit(by, "user.update", {"user_id": uid, "role": role, "active": active, "password_reset": bool(password)})

    def login(self, username: str, password: str, hours: int) -> tuple[str | None, str]:
        now = time.time()
        with self.conn() as c:
            u = c.one("SELECT * FROM users WHERE username=:u AND active=1", u=username.strip().lower())
            if u is None or u["pw_hash"] == "external":
                verify_password(password, hash_password("timing-equaliser-1"))
                return None, "اسم المستخدم أو كلمة المرور غير صحيحة"
            if u["locked_until"] > now:
                return None, f"الحساب مقفل مؤقتاً بعد محاولات خاطئة، حاول بعد {int((u['locked_until'] - now) // 60) + 1} دقيقة"
            if not verify_password(password, u["pw_hash"]):
                failed = u["failed"] + 1
                c.x("UPDATE users SET failed=:f, locked_until=:l WHERE id=:i",
                    f=0 if failed >= LOCK_AFTER else failed, l=now + LOCK_SECONDS if failed >= LOCK_AFTER else 0, i=u["id"])
                return None, "اسم المستخدم أو كلمة المرور غير صحيحة"
            c.x("UPDATE users SET failed=0, locked_until=0 WHERE id=:i", i=u["id"])
        return self.open_session(u["id"], hours), ""

    def open_session(self, user_id: int, hours: int, ip: str | None = None) -> str:
        token, now = secrets.token_urlsafe(32), time.time()
        with self.conn() as c:
            c.x("INSERT INTO sessions(token_hash,user_id,expires,created,last_seen,ip) VALUES (:h,:u,:e,:c,:c,:ip)",
                h=_h(token), u=user_id, e=now + hours * 3600, c=now, ip=ip)
        self.audit(user_id, "login", ip=ip)
        return token

    def tag_session(self, token: str, ip: str | None):
        with self.conn() as c:
            c.x("UPDATE sessions SET ip=:ip WHERE token_hash=:h", ip=ip, h=_h(token))

    def user_for(self, token: str | None, idle_seconds: float = 0):
        """The signed-in user, or None. A session unused for `idle_seconds` ends (0 = no idle limit)."""
        if not token:
            return None
        now, h = time.time(), _h(token)
        with self.conn() as c:
            row = c.one("SELECT u.id,u.username,u.display_name,u.role,u.category,s.last_seen,s.created FROM sessions s "
                        "JOIN users u ON u.id=s.user_id WHERE s.token_hash=:h AND s.expires>:t AND u.active=1", h=h, t=now)
            if row is None:
                return None
            seen = row.pop("last_seen") or row.pop("created")
            row.pop("created", None)
            # the idle limit protects staff accounts; a visitor session holds no privilege to protect
            if idle_seconds and row["role"] != VISITOR and now - seen > idle_seconds:
                c.x("DELETE FROM sessions WHERE token_hash=:h", h=h)
                return None
            if now - seen > 60:                                   # one write a minute per session, not per request
                c.x("UPDATE sessions SET last_seen=:t WHERE token_hash=:h", t=now, h=h)
            return row

    def logout(self, token: str):
        with self.conn() as c:
            c.x("DELETE FROM sessions WHERE token_hash=:h", h=_h(token))

    # ------------------------------------------------------------------ conversations
    def new_conversation(self, user_id: int) -> int:
        with self.conn() as c:
            return c.val("INSERT INTO conversations(user_id,created) VALUES (:u,:t) RETURNING id", u=user_id, t=time.time())

    def owns_conversation(self, user_id: int, conv_id: int) -> bool:
        with self.conn() as c:
            return c.val("SELECT 1 FROM conversations WHERE id=:c AND user_id=:u", c=conv_id, u=user_id) is not None

    def recent_questions(self, user_id: int, seconds: int = 60) -> int:
        """Shared across worker processes: the rate limit counts stored questions, not process memory."""
        with self.conn() as c:
            return c.val("SELECT COUNT(*) FROM messages m JOIN conversations v ON v.id=m.conversation_id "
                         "WHERE v.user_id=:u AND m.role='user' AND m.created>:t", u=user_id, t=time.time() - seconds)

    def add_message(self, conv_id: int, role: str, text_: str, **meta) -> int:
        with self.conn() as c:
            mid = c.val(
                "INSERT INTO messages(conversation_id,role,text,kind,system,kb_ids,model,grounded,latency_ms,cover,sem_sim,used_query,created) "
                "VALUES (:cv,:r,:tx,:k,:s,:kb,:m,:g,:l,:co,:se,:uq,:t) RETURNING id",
                cv=conv_id, r=role, tx=text_, k=meta.get("kind"), s=meta.get("system"),
                kb=json.dumps(meta.get("kb_ids", [])), m=meta.get("model"), g=meta.get("grounded"),
                l=meta.get("latency_ms"), co=meta.get("cover"), se=meta.get("sem_sim"), uq=meta.get("used_query"), t=time.time())
            if meta.get("kind") == "not_found":
                c.x("INSERT INTO review_items(kind,message_id) VALUES ('gap',:m)", m=mid)
            return mid

    def update_message_text(self, mid: int, text_: str, grounded: int | None, latency_ms: int):
        with self.conn() as c:
            c.x("UPDATE messages SET text=:t, grounded=:g, latency_ms=:l WHERE id=:i", t=text_, g=grounded, l=latency_ms, i=mid)

    def last_user_question(self, conv_id: int) -> str | None:
        with self.conn() as c:
            return c.val("SELECT m.text FROM messages m WHERE m.conversation_id=:c AND m.role='user' AND EXISTS "
                         "(SELECT 1 FROM messages b WHERE b.conversation_id=m.conversation_id AND b.id>m.id AND b.kind='answer') "
                         "ORDER BY m.id DESC LIMIT 1", c=conv_id)

    # ------------------------------------------------------------------ ratings
    def rate_answer(self, user_id: int, message_id: int, value: str, reason: str | None) -> bool:
        if value not in ("up", "down") or (reason and reason not in REASONS):
            return False
        with self.conn() as c:
            ok = c.val("SELECT 1 FROM messages m JOIN conversations v ON v.id=m.conversation_id "
                       "WHERE m.id=:m AND m.role='bot' AND m.kind='answer' AND v.user_id=:u", m=message_id, u=user_id)
            if not ok:
                return False
            c.x("INSERT INTO answer_ratings VALUES (:m,:u,:v,:r,:t) ON CONFLICT(message_id) DO UPDATE SET "
                "value=excluded.value, reason=excluded.reason, created=excluded.created",
                m=message_id, u=user_id, v=value, r=reason if value == "down" else None, t=time.time())
            if value == "down":
                c.x("INSERT INTO review_items(kind,message_id) VALUES ('rating',:m) ON CONFLICT(message_id) DO UPDATE SET "
                    "status=CASE WHEN review_items.status='dismissed' THEN 'open' ELSE review_items.status END", m=message_id)
            else:
                c.x("DELETE FROM review_items WHERE message_id=:m AND kind='rating' AND status='open'", m=message_id)
        return True

    def rate_session(self, user_id: int, conv_id: int, score: int, comment: str | None) -> bool:
        if not (1 <= score <= 5) or not self.owns_conversation(user_id, conv_id):
            return False
        with self.conn() as c:
            c.x("INSERT INTO session_ratings VALUES (:c,:u,:s,:m,:t) ON CONFLICT(conversation_id) DO UPDATE SET "
                "score=excluded.score, comment=excluded.comment, created=excluded.created",
                c=conv_id, u=user_id, s=score, m=(comment or "")[:500], t=time.time())
        return True

    # ------------------------------------------------------------------ knowledge base
    def kb_count(self) -> int:
        with self.conn() as c:
            return c.val("SELECT COUNT(*) FROM kb_entries WHERE status='active'")

    def import_kb(self, entries: list[dict], systems: list[dict], by=None) -> dict:
        """Load a build of kb/build_kb.py. Entries edited from the dashboard are never overwritten."""
        now = time.time()
        stats = {"added": 0, "updated": 0, "removed": 0, "kept_admin": 0}
        with self.conn() as c:
            for pos, s in enumerate(systems):
                c.x("INSERT INTO systems(name,position,description) VALUES (:n,:p,:d) ON CONFLICT(name) DO UPDATE SET position=excluded.position, "
                    "description=CASE WHEN COALESCE(systems.description,'')='' THEN excluded.description ELSE systems.description END",
                    n=s["name"], p=pos, d=s.get("description", ""))
            existing = {r["id"]: r for r in c.all("SELECT id, source, status FROM kb_entries")}
            seen, new_rows = set(), []
            for e in entries:
                seen.add(e["id"])
                old = existing.get(e["id"])
                flags = json.dumps(e["flags"], ensure_ascii=False)
                variants = json.dumps(e.get("variants", []), ensure_ascii=False)
                if old is None:
                    new_rows.append({"i": e["id"], "s": e["system"], "tp": e["topic"], "a": e["article"], "q": e["question"],
                                     "an": e["answer"], "f": flags, "v": variants, "t": now, "b": by})
                    stats["added"] += 1
                elif old["source"] != "import":
                    stats["kept_admin"] += 1
                elif old["status"] == "deleted":
                    c.x("UPDATE kb_entries SET status='active', flags=:f, variants=:v, updated=:t WHERE id=:i",
                        f=flags, v=variants, t=now, i=e["id"])
                    stats["updated"] += 1
                else:
                    c.x("UPDATE kb_entries SET topic=:tp, article=:a, flags=:f, variants=:v WHERE id=:i",
                        tp=e["topic"], a=e["article"], f=flags, v=variants, i=e["id"])
            if new_rows:  # one round trip for thousands of rows
                c.c.execute(text("INSERT INTO kb_entries(id,system,topic,article,question,answer,flags,variants,status,source,version,updated,updated_by) "
                                 "VALUES (:i,:s,:tp,:a,:q,:an,:f,:v,'active','import',1,:t,:b)"), new_rows)
            for eid, old in existing.items():
                if eid not in seen and old["source"] == "import" and old["status"] != "deleted":
                    c.x("UPDATE kb_entries SET status='deleted', updated=:t WHERE id=:i", t=now, i=eid)
                    stats["removed"] += 1
            for s in systems:  # automatic suggestions are refreshed; ones pinned from the dashboard stay
                pinned = {r["position"] for r in c.all("SELECT position FROM suggestions WHERE system=:s AND source='admin'", s=s["name"])}
                c.x("DELETE FROM suggestions WHERE system=:s AND source='auto'", s=s["name"])
                free = [p for p in range(5) if p not in pinned]
                for p, q in zip(free, s["suggested"]):
                    c.x("INSERT INTO suggestions(system,position,entry_id,source) VALUES (:s,:p,:e,'auto') ON CONFLICT DO NOTHING",
                        s=s["name"], p=p, e=q["id"])
            self._bump_kb(c)
        self.audit(by, "kb.import", stats)
        return stats

    def kb_active(self) -> tuple[list[dict], list[str], dict[str, list[str]]]:
        with self.conn() as c:
            systems = [r["name"] for r in c.all(
                "SELECT s.name FROM systems s WHERE EXISTS (SELECT 1 FROM kb_entries e WHERE e.system=s.name AND e.status='active') "
                "ORDER BY s.position, s.name")]
            entries = c.all("SELECT id, system, topic, article, question, answer, flags, variants, source, effective_date FROM kb_entries "
                            "WHERE status='active' ORDER BY updated, id")
            sugg: dict[str, list[str]] = {}
            for r in c.all("SELECT s.system, s.entry_id FROM suggestions s JOIN kb_entries e ON e.id=s.entry_id "
                           "WHERE e.status='active' ORDER BY s.system, s.position"):
                sugg.setdefault(r["system"], []).append(r["entry_id"])
        for e in entries:
            e["flags"] = json.loads(e["flags"])
            e["variants"] = json.loads(e["variants"] or "[]")
        return entries, systems, sugg

    def kb_get(self, eid: str) -> dict | None:
        with self.conn() as c:
            d = c.one("SELECT * FROM kb_entries WHERE id=:i", i=eid)
            if not d:
                return None
            d["flags"] = json.loads(d["flags"])
            d["variants"] = json.loads(d.get("variants") or "[]")
            d["history"] = [h | {"snapshot": json.loads(h["snapshot"])} for h in c.all(
                "SELECT h.version, h.snapshot, h.changed_at, h.note, u.username FROM kb_history h LEFT JOIN users u ON u.id=h.changed_by "
                "WHERE h.entry_id=:i ORDER BY h.version DESC", i=eid)]
            return d

    def kb_search(self, q: str = "", system: str | None = None, status: str = "active", flag: str | None = None,
                  source: str | None = None, offset: int = 0, limit: int = 50) -> dict:
        where, p = ["1=1"], {}
        if status != "any":
            where.append("status=:st"); p["st"] = status
        if system:
            where.append("system=:sy"); p["sy"] = system
        if flag:
            where.append("flags LIKE :fl"); p["fl"] = f'%"{flag}"%'
        if source:
            where.append("source=:so"); p["so"] = source
        if q:
            esc = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")      # a literal search, not a pattern
            where.append("(question LIKE :q ESCAPE '\\' OR answer LIKE :q ESCAPE '\\' OR id=:qi)"); p.update(q=f"%{esc}%", qi=q)
        sql = " AND ".join(where)                                          # fixed fragments, values are bound
        with self.conn() as c:
            total = c.val(f"SELECT COUNT(*) FROM kb_entries WHERE {sql}", **p)  # nosec B608
            rows = c.all(f"SELECT id, system, article, question, answer, flags, status, source, version, updated FROM kb_entries "  # nosec B608
                         f"WHERE {sql} ORDER BY updated DESC, id LIMIT :lim OFFSET :off", lim=min(limit, 200), off=offset, **p)
        for r in rows:
            r["flags"] = json.loads(r["flags"])
        return {"total": total, "rows": rows}

    def _snapshot(self, c: _Conn, eid: str, by, note: str):
        r = c.one("SELECT * FROM kb_entries WHERE id=:i", i=eid)
        c.x("INSERT INTO kb_history(entry_id,version,snapshot,changed_by,changed_at,note) VALUES (:e,:v,:s,:b,:t,:n)",
            e=eid, v=r["version"], s=json.dumps(r, ensure_ascii=False), b=by, t=time.time(), n=note)

    def _ensure_system(self, c: _Conn, system: str):
        if not c.val("SELECT 1 FROM systems WHERE name=:n", n=system):
            pos = c.val("SELECT COALESCE(MAX(position),0)+1 FROM systems")
            c.x("INSERT INTO systems(name,position,description) VALUES (:n,:p,'')", n=system, p=pos)

    def kb_create(self, system: str, question: str, answer: str, by: int, source: str = "admin",
                  article: int | None = None, topic: str = "") -> str:
        question, answer, system = " ".join(question.split()), answer.strip(), " ".join(system.split())
        if len(question) < 5 or len(answer) < 2 or not system:
            raise ValueError("السؤال والإجابة والنظام مطلوبة")
        if source not in ("admin", "correction"):
            raise ValueError("مصدر غير صالح")
        eid = "KA-" + secrets.token_hex(4)
        with self.conn() as c:
            self._ensure_system(c, system)
            c.x("INSERT INTO kb_entries(id,system,topic,article,question,answer,flags,status,source,version,updated,updated_by) "
                "VALUES (:i,:s,:tp,:a,:q,:an,'[]','active',:so,1,:t,:b)",
                i=eid, s=system, tp=topic, a=article, q=question, an=answer, so=source, t=time.time(), b=by)
            self._bump_kb(c)
        self.audit(by, "kb.create", {"id": eid, "system": system, "source": source})
        return eid

    def kb_put_article(self, system: str, article: int, text: str, by=None, chapter: str = "",
                       effective_date: str | None = None, note: str = "") -> tuple[str, str]:
        """An article's official text (python -m fatin import-articles). One entry per system and article, with a
        stable id, so importing the same table again updates it. Returns (id, "added" | "updated" | "same")."""
        system, text = " ".join(system.split()), text.strip()
        eid = "KT-" + hashlib.sha256(f"{system}|{article}".encode()).hexdigest()[:10]
        from .textnorm import unit
        u = unit(system)
        question = f"ما هو {u} ({article}) في {system}؟" if u == "البند" else f"ما هي المادة ({article}) في {system}؟"
        variants = json.dumps([f"نص {u} {article} من {system}", f"{u} {article} {system}"], ensure_ascii=False)
        flags = json.dumps(["article_text"])
        with self.conn() as c:
            self._ensure_system(c, system)
            old = c.one("SELECT answer, topic, effective_date, status FROM kb_entries WHERE id=:i", i=eid)
            if old is None:
                c.x("INSERT INTO kb_entries(id,system,topic,article,question,answer,flags,variants,status,source,version,updated,updated_by,effective_date) "
                    "VALUES (:i,:s,:tp,:a,:q,:an,:f,:v,'active','official',1,:t,:b,:d)",
                    i=eid, s=system, tp=chapter, a=article, q=question, an=text, f=flags, v=variants, t=time.time(), b=by, d=effective_date)
                outcome = "added"
            elif (old["answer"], old["topic"] or "", old["effective_date"], old["status"]) == (text, chapter, effective_date, "active") \
                    and c.val("SELECT COUNT(*) FROM kb_entries WHERE id LIKE :p AND status='active'", p=f"{eid}-%"):
                return eid, "same"
            else:
                self._snapshot(c, eid, by, note or "official text")
                c.x("UPDATE kb_entries SET answer=:an, topic=:tp, effective_date=:d, question=:q, flags=:f, variants=:v, status='active', "
                    "version=version+1, updated=:t, updated_by=:b WHERE id=:i",
                    an=text, tp=chapter, d=effective_date, q=question, f=flags, v=variants, t=time.time(), b=by, i=eid)
                outcome = "updated"
            self._put_passages(c, eid, system, article, text, chapter, effective_date, by)
            self._bump_kb(c)
        self.audit(by, "kb.article", {"id": eid, "system": system, "article": article, "outcome": outcome, "note": note[:300]})
        return eid, outcome

    def _put_passages(self, c, eid, system, article, text, chapter, effective_date, by):
        """The article's searchable pieces: «<eid>-1»، «<eid>-2» … (flag article_part). They answer; the
        article entry itself is shown as their source."""
        from .articles import passages
        from .textnorm import unit
        parts = passages(text)
        now = time.time()
        for k, (lead, body) in enumerate(parts, start=1):
            pid = f"{eid}-{k}"
            q = f"{lead} ({unit(system)} {article} من {system})"
            if c.val("SELECT 1 FROM kb_entries WHERE id=:i", i=pid):
                c.x("UPDATE kb_entries SET question=:q, answer=:an, topic=:tp, effective_date=:d, status='active', "
                    "version=version+1, updated=:t, updated_by=:b WHERE id=:i",
                    q=q, an=body, tp=chapter, d=effective_date, t=now, b=by, i=pid)
            else:
                c.x("INSERT INTO kb_entries(id,system,topic,article,question,answer,flags,variants,status,source,version,updated,updated_by,effective_date) "
                    "VALUES (:i,:s,:tp,:a,:q,:an,:f,'[]','active','official',1,:t,:b,:d)",
                    i=pid, s=system, tp=chapter, a=article, q=q, an=body, f=json.dumps(["article_part"]), t=now, b=by, d=effective_date)
        for r in c.all("SELECT id FROM kb_entries WHERE id LIKE :p AND status='active'", p=f"{eid}-%"):
            if r["id"].rsplit("-", 1)[1].isdigit() and int(r["id"].rsplit("-", 1)[1]) > len(parts):
                c.x("UPDATE kb_entries SET status='deleted', updated=:t WHERE id=:i", t=now, i=r["id"])

    def kb_update(self, eid: str, by: int, note: str = "", expected_version: int | None = None, **fields) -> bool:
        """expected_version: the version the editor saw; a newer one means someone else saved in between."""
        allowed = ("question", "answer", "system", "article", "status", "topic", "effective_date", "variants")
        fields = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if "variants" in fields:
            fields["variants"] = json.dumps([q.strip() for q in fields["variants"] if q and q.strip()][:20], ensure_ascii=False)
        if not fields:
            return False
        if "status" in fields and fields["status"] not in ("active", "disabled"):
            raise ValueError("حالة غير صالحة")
        with self.conn() as c:
            current = c.val("SELECT version FROM kb_entries WHERE id=:i", i=eid)
            if current is None:
                return False
            if expected_version is not None and int(current) != int(expected_version):
                raise KbConflict(f"عدّل شخص آخر هذا البند بعد فتحك له (الإصدار الحالي {current}). أعد فتحه وراجع التعديل.")
            if "system" in fields:
                self._ensure_system(c, fields["system"])
            self._snapshot(c, eid, by, note)
            sets = ", ".join(f"{k}=:{k}" for k in fields)                 # keys whitelisted above
            extra = {}
            if {"question", "answer"} & set(fields):
                # an editor's change settles the review flags; what the entry IS (an article's text) stays
                sets += ", flags=:_f, source=CASE WHEN source='import' THEN 'admin' ELSE source END"
                extra["_f"] = self._kept_flags(c, eid)
            c.x(f"UPDATE kb_entries SET {sets}, version=version+1, updated=:_t, updated_by=:_b WHERE id=:_i",  # nosec B608
                _t=time.time(), _b=by, _i=eid, **fields, **extra)
            self._bump_kb(c)
        self.audit(by, "kb.update", {"id": eid, "fields": sorted(fields), "note": note})
        return True

    STRUCTURAL_FLAGS = ("article_text", "sourced", "unsourced", "superseded")

    def _kept_flags(self, c, eid: str) -> str:
        flags = json.loads(c.val("SELECT flags FROM kb_entries WHERE id=:i", i=eid) or "[]")
        return json.dumps([f for f in flags if f in self.STRUCTURAL_FLAGS])

    def kb_clear_flags(self, eid: str, by: int, note: str = "approved") -> bool:
        with self.conn() as c:
            if not c.val("SELECT 1 FROM kb_entries WHERE id=:i", i=eid):
                return False
            self._snapshot(c, eid, by, note)
            c.x("UPDATE kb_entries SET flags=:f, version=version+1, updated=:t, updated_by=:b, "
                "source=CASE WHEN source='import' THEN 'admin' ELSE source END WHERE id=:i",
                f=self._kept_flags(c, eid), t=time.time(), b=by, i=eid)
            self._bump_kb(c)
        self.audit(by, "kb.approve", {"id": eid})
        return True

    def set_suggestions(self, system: str, entry_ids: list[str], by: int):
        with self.conn() as c:
            c.x("DELETE FROM suggestions WHERE system=:s", s=system)
            for p, eid in enumerate(entry_ids[:5]):
                c.x("INSERT INTO suggestions(system,position,entry_id,source) VALUES (:s,:p,:e,'admin')", s=system, p=p, e=eid)
            self._bump_kb(c)
        self.audit(by, "kb.suggestions", {"system": system, "ids": entry_ids[:5]})

    def update_system(self, name: str, by: int, description: str | None = None, position: int | None = None):
        with self.conn() as c:
            if description is not None:
                c.x("UPDATE systems SET description=:d WHERE name=:n", d=description.strip()[:500], n=name)
            if position is not None:
                c.x("UPDATE systems SET position=:p WHERE name=:n", p=position, n=name)
            self._bump_kb(c)
        self.audit(by, "kb.system", {"name": name})

    def systems_overview(self):
        with self.conn() as c:
            return c.all(
                "SELECT s.name, s.position, s.description, "
                "(SELECT COUNT(*) FROM kb_entries e WHERE e.system=s.name AND e.status='active') AS entries, "
                "(SELECT COUNT(*) FROM kb_entries e WHERE e.system=s.name AND e.status='active' AND e.flags<>'[]') AS flagged "
                "FROM systems s ORDER BY s.position")

    # ------------------------------------------------------------------ review queues
    _Q = ("(SELECT q.text FROM messages q WHERE q.conversation_id=m.conversation_id AND q.role='user' AND q.id<m.id "
          "ORDER BY q.id DESC LIMIT 1)")

    def review_queue(self, kind: str, status: str = "open", limit: int = 100) -> list[dict]:
        with self.conn() as c:
            rows = c.all(
                "SELECT r.id, r.kind, r.status, r.resolution, r.entry_id, r.resolved_at, m.id AS message_id, m.text AS answer, "
                f"m.kind AS decision, m.system, m.kb_ids, m.created, ar.reason, ar.value, {self._Q} AS question "  # nosec B608 - constant
                "FROM review_items r JOIN messages m ON m.id=r.message_id LEFT JOIN answer_ratings ar ON ar.message_id=m.id "
                "WHERE r.kind=:k AND r.status=:s ORDER BY m.created DESC LIMIT :n", k=kind, s=status, n=limit)
        for r in rows:
            r["kb_ids"] = json.loads(r["kb_ids"] or "[]")
        return rows

    def review_item(self, item_id: int) -> dict | None:
        with self.conn() as c:
            d = c.one(f"SELECT r.*, m.kb_ids, m.system, {self._Q} AS question FROM review_items r "  # nosec B608 - constant
                      "JOIN messages m ON m.id=r.message_id WHERE r.id=:i", i=item_id)
        if d:
            d["kb_ids"] = json.loads(d["kb_ids"] or "[]")
        return d

    def resolve_review(self, item_id: int, by: int, status: str, resolution: str, entry_id: str | None = None) -> bool:
        if status not in ("resolved", "dismissed"):
            return False
        with self.conn() as c:
            n = c.x("UPDATE review_items SET status=:s, resolution=:r, entry_id=:e, resolved_by=:b, resolved_at=:t WHERE id=:i",
                    s=status, r=resolution[:500], e=entry_id, b=by, t=time.time(), i=item_id).rowcount
        self.audit(by, "review." + status, {"item": item_id, "entry_id": entry_id})
        return n == 1

    # ------------------------------------------------------------------ metrics for the dashboard
    def overview(self, days: int = 30) -> dict:
        since = time.time() - days * 86400
        up = "SUM(CASE WHEN value='up' THEN 1 ELSE 0 END)"
        with self.conn() as c:
            k = c.one(
                "SELECT COUNT(*) FILTER (WHERE role='user') AS questions, "
                "COUNT(*) FILTER (WHERE kind='answer') AS answers, COUNT(*) FILTER (WHERE kind LIKE 'clarify%') AS clarify, "
                "COUNT(*) FILTER (WHERE kind='not_found') AS not_found, "
                "AVG(grounded) FILTER (WHERE kind='answer' AND grounded IS NOT NULL) AS grounded_rate "
                "FROM messages WHERE created>=:s", s=since)
            k["conversations"] = c.val("SELECT COUNT(*) FROM conversations WHERE created>=:s", s=since)
            k["active_users"] = c.val("SELECT COUNT(DISTINCT user_id) FROM conversations WHERE created>=:s", s=since)
            lat = [r["latency_ms"] for r in c.all(
                "SELECT latency_ms FROM messages WHERE kind='answer' AND latency_ms IS NOT NULL AND created>=:s ORDER BY latency_ms", s=since)]
            k["latency_p50"] = lat[len(lat) // 2] if lat else None
            k["latency_p90"] = lat[min(len(lat) - 1, int(len(lat) * 0.9))] if lat else None
            r = c.one(f"SELECT COUNT(*) AS n, {up} AS up FROM answer_ratings WHERE created>=:s", s=since)  # nosec B608 - constant
            k["rated"], k["helpful_pct"] = r["n"], (round(100 * r["up"] / r["n"]) if r["n"] else None)
            r = c.one("SELECT COUNT(*) AS n, AVG(score) AS a FROM session_ratings WHERE created>=:s", s=since)
            k["session_ratings"], k["session_avg"] = r["n"], (round(float(r["a"]), 2) if r["a"] else None)
            k["open_reviews"] = c.val("SELECT COUNT(*) FROM review_items WHERE status='open' AND kind='rating'")
            k["open_gaps"] = c.val("SELECT COUNT(*) FROM review_items WHERE status='open' AND kind='gap'")
            day = self._day("created")
            daily = c.all(
                f"SELECT {day} AS day, COUNT(*) FILTER (WHERE kind='answer') AS answer, "  # nosec B608 - constant expression
                "COUNT(*) FILTER (WHERE kind LIKE 'clarify%') AS clarify, COUNT(*) FILTER (WHERE kind='not_found') AS not_found "
                f"FROM messages WHERE role='bot' AND created>=:s GROUP BY {day} ORDER BY 1", s=since, tz=self.tz)
            by_system = c.all(
                "SELECT m.system, COUNT(*) AS answers, SUM(CASE WHEN ar.value='up' THEN 1 ELSE 0 END) AS up, "
                "SUM(CASE WHEN ar.value='down' THEN 1 ELSE 0 END) AS down "
                "FROM messages m LEFT JOIN answer_ratings ar ON ar.message_id=m.id "
                "WHERE m.kind='answer' AND m.created>=:s GROUP BY m.system ORDER BY 2 DESC", s=since)
            reasons = c.all("SELECT reason, COUNT(*) AS n FROM answer_ratings WHERE value='down' AND reason IS NOT NULL "
                            "AND created>=:s GROUP BY reason ORDER BY 2 DESC", s=since)
            intents = c.all("SELECT kind, COUNT(*) AS n FROM messages WHERE kind LIKE 'chat:%' AND created>=:s GROUP BY kind ORDER BY 2 DESC", s=since)
            rday = self._day("created")
            rated_daily = c.all(f"SELECT {rday} AS day, SUM(CASE WHEN value='up' THEN 1 ELSE 0 END) AS up, "  # nosec B608 - constant
                                "SUM(CASE WHEN value='down' THEN 1 ELSE 0 END) AS down FROM answer_ratings "
                                f"WHERE created>=:s GROUP BY {rday} ORDER BY 1", s=since, tz=self.tz)
            k["fallbacks"] = c.val("SELECT COUNT(*) FROM messages WHERE kind='answer' AND grounded=0 AND created>=:s", s=since)
            k["urgent"] = c.val("SELECT COUNT(*) FROM messages WHERE kind IN ('chat:emergency','chat:distress') AND created>=:s", s=since)
        if k["grounded_rate"] is not None:
            k["grounded_rate"] = round(float(k["grounded_rate"]), 3)
        rd = {r["day"]: r for r in rated_daily}
        for d in daily:
            d["up"], d["down"] = (rd.get(d["day"]) or {}).get("up") or 0, (rd.get(d["day"]) or {}).get("down") or 0
        return {"days": days, "kpis": k, "daily": daily, "by_system": by_system, "reasons": reasons,
                "intents": [{"intent": r["kind"].split(":", 1)[1], "n": r["n"]} for r in intents]}

    # ------------------------------------------------------------------ conversations (supervision)
    CONV_FILTERS = {
        "all": "1=1",
        "not_found": "EXISTS (SELECT 1 FROM messages x WHERE x.conversation_id=v.id AND x.kind='not_found')",
        "down": "EXISTS (SELECT 1 FROM messages x JOIN answer_ratings ar ON ar.message_id=x.id WHERE x.conversation_id=v.id AND ar.value='down')",
        "urgent": "EXISTS (SELECT 1 FROM messages x WHERE x.conversation_id=v.id AND x.kind IN ('chat:emergency','chat:distress'))",
        "private": "EXISTS (SELECT 1 FROM messages x WHERE x.conversation_id=v.id AND x.kind='chat:private')",
        "fallback": "EXISTS (SELECT 1 FROM messages x WHERE x.conversation_id=v.id AND x.kind='answer' AND x.grounded=0)",
    }

    def conversations(self, days: int = 7, filter_: str = "all", q: str = "", offset: int = 0, limit: int = 50) -> dict:
        """Conversations for supervisors, newest first. No name is shown: who asked is not what is reviewed."""
        cond = self.CONV_FILTERS.get(filter_)
        if cond is None:
            raise ValueError("تصفية غير معروفة")
        where, p = [cond, "v.created>=:s"], {"s": time.time() - days * 86400}
        if q:
            esc = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where.append("EXISTS (SELECT 1 FROM messages y WHERE y.conversation_id=v.id AND y.role='user' AND y.text LIKE :q ESCAPE '\\')")
            p["q"] = f"%{esc}%"
        sql = " AND ".join(where)                     # fixed fragments chosen above; values are bound
        with self.conn() as c:
            total = c.val(f"SELECT COUNT(*) FROM conversations v WHERE {sql}", **p)  # nosec B608
            rows = c.all(
                "SELECT v.id, v.created, "  # nosec B608 - fixed fragments
                "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id=v.id AND m.role='user') AS questions, "
                "(SELECT m.text FROM messages m WHERE m.conversation_id=v.id AND m.role='user' ORDER BY m.id LIMIT 1) AS first_question, "
                "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id=v.id AND m.kind='not_found') AS not_found, "
                "(SELECT COUNT(*) FROM messages m JOIN answer_ratings ar ON ar.message_id=m.id WHERE m.conversation_id=v.id AND ar.value='down') AS down, "
                "(SELECT COUNT(*) FROM messages m JOIN answer_ratings ar ON ar.message_id=m.id WHERE m.conversation_id=v.id AND ar.value='up') AS up, "
                "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id=v.id AND m.kind IN ('chat:emergency','chat:distress')) AS urgent, "
                "(SELECT score FROM session_ratings sr WHERE sr.conversation_id=v.id) AS score "
                f"FROM conversations v WHERE {sql} ORDER BY v.created DESC, v.id DESC LIMIT :lim OFFSET :off",
                lim=min(limit, 200), off=max(0, offset), **p)
        return {"total": total, "rows": [r for r in rows if r["questions"]]}

    def conversation(self, cid: int) -> dict | None:
        with self.conn() as c:
            v = c.one("SELECT v.id, v.created, u.role FROM conversations v JOIN users u ON u.id=v.user_id WHERE v.id=:i", i=cid)
            if not v:
                return None
            msgs = c.all("SELECT m.id, m.role, m.text, m.kind, m.system, m.kb_ids, m.model, m.grounded, m.latency_ms, m.cover, "
                         "m.sem_sim, m.used_query, m.created, ar.value AS rating, ar.reason AS reason "
                         "FROM messages m LEFT JOIN answer_ratings ar ON ar.message_id=m.id "
                         "WHERE m.conversation_id=:i ORDER BY m.id", i=cid)
            score = c.val("SELECT score FROM session_ratings WHERE conversation_id=:i", i=cid)
        for m in msgs:
            m["kb_ids"] = json.loads(m["kb_ids"]) if m["kb_ids"] else []
        return {"id": v["id"], "created": v["created"], "visitor": v["role"] == VISITOR, "score": score, "messages": msgs}

    # ------------------------------------------------------------------ content coverage
    def coverage(self, days: int = 30) -> list[dict]:
        """Per system: what the knowledge base holds next to what employees asked and how it went."""
        since = time.time() - days * 86400
        with self.conn() as c:
            content = c.all(
                "SELECT system, COUNT(*) AS entries, "
                "SUM(CASE WHEN flags LIKE '%\"article_text\"%' THEN 1 ELSE 0 END) AS article_texts, "
                "COUNT(DISTINCT article) AS articles, "
                "SUM(CASE WHEN flags LIKE '%\"short_answer\"%' THEN 1 ELSE 0 END) AS short_answers, "
                "SUM(CASE WHEN flags LIKE '%\"conflict\"%' OR flags LIKE '%\"unstated\"%' THEN 1 ELSE 0 END) AS to_review "
                "FROM kb_entries WHERE status='active' GROUP BY system")
            use = {r["system"]: r for r in c.all(
                "SELECT m.system, COUNT(*) AS answers, SUM(CASE WHEN ar.value='up' THEN 1 ELSE 0 END) AS up, "
                "SUM(CASE WHEN ar.value='down' THEN 1 ELSE 0 END) AS down, "
                "SUM(CASE WHEN m.grounded=0 THEN 1 ELSE 0 END) AS fallbacks "
                "FROM messages m LEFT JOIN answer_ratings ar ON ar.message_id=m.id "
                "WHERE m.kind='answer' AND m.created>=:s GROUP BY m.system", s=since)}
            order = {r["name"]: r["position"] for r in c.all("SELECT name, position FROM systems")}
        out = []
        for r in content:
            u = use.get(r["system"], {})
            rated = (u.get("up") or 0) + (u.get("down") or 0)
            out.append({**r, "answers": u.get("answers") or 0, "up": u.get("up") or 0, "down": u.get("down") or 0,
                        "fallbacks": u.get("fallbacks") or 0, "helpful_pct": round(100 * (u.get("up") or 0) / rated) if rated else None})
        out.sort(key=lambda r: (order.get(r["system"], 999), r["system"]))
        return out

    # ------------------------------------------------------------------ what employees ask (dashboard)
    def record_calc(self, user_id: int, calc: str):
        with self.conn() as c:
            c.x("INSERT INTO calc_uses(calc,user_id,created) VALUES (:k,:u,:t)", k=calc[:32], u=user_id, t=time.time())

    def insights(self, days: int = 30, limit: int = 25) -> dict:
        """The subjects employees ask about most (by the entry that answered them), how useful the answers were,
        and who asked by category and department once the portal sends them. No names, no question texts."""
        since = time.time() - days * 86400
        with self.conn() as c:
            rows = c.all(
                "SELECT m.kb_ids, m.system, u.category, u.department, ar.value AS rating FROM messages m "
                "JOIN conversations v ON v.id=m.conversation_id JOIN users u ON u.id=v.user_id "
                "LEFT JOIN answer_ratings ar ON ar.message_id=m.id "
                "WHERE m.role='bot' AND m.kind='answer' AND m.created>=:s", s=since)
            calcs = c.all("SELECT calc, COUNT(*) AS uses, COUNT(DISTINCT user_id) AS people FROM calc_uses "
                          "WHERE created>=:s GROUP BY calc ORDER BY uses DESC", s=since)
            known = c.val("SELECT COUNT(*) FROM users WHERE category IS NOT NULL")
        by_entry: dict[str, dict] = {}
        by_cat: dict[str, int] = {}
        by_dept: dict[str, int] = {}
        for r in rows:
            try:
                ids = json.loads(r["kb_ids"] or "[]")
            except ValueError:
                ids = []
            if not ids:
                continue
            e = by_entry.setdefault(ids[0], {"entry_id": ids[0], "system": r["system"], "asked": 0, "up": 0, "down": 0, "categories": {}})
            e["asked"] += 1
            e["up"] += r["rating"] == "up"
            e["down"] += r["rating"] == "down"
            cat = r["category"] or "unknown"
            e["categories"][cat] = e["categories"].get(cat, 0) + 1
            by_cat[cat] = by_cat.get(cat, 0) + 1
            if r["department"]:
                by_dept[r["department"]] = by_dept.get(r["department"], 0) + 1
        top = sorted(by_entry.values(), key=lambda e: -e["asked"])[:limit]
        if top:
            with self.conn() as c:
                q = {r["id"]: r for r in c.all(
                    f"SELECT id, question, article FROM kb_entries WHERE id IN ({','.join(':i%d' % n for n in range(len(top)))})",  # nosec B608
                    **{f"i{n}": e["entry_id"] for n, e in enumerate(top)})}
            for e in top:
                k = q.get(e["entry_id"], {})
                e["question"], e["article"] = k.get("question", ""), k.get("article")
                rated = e["up"] + e["down"]
                e["helpful_pct"] = round(100 * e["up"] / rated) if rated else None
        return {"days": days, "answers": sum(by_cat.values()), "top": top, "by_category": by_cat,
                "by_department": sorted(({"department": d, "asked": n} for d, n in by_dept.items()), key=lambda x: -x["asked"])[:20],
                "identified_users": known, "calculators": calcs}

    # ------------------------------------------------------------------ evaluation
    def eval_cases(self) -> list[dict]:
        with self.conn() as c:
            return c.all("SELECT * FROM eval_cases ORDER BY id")

    def seed_eval_cases(self, cases: list[dict]):
        """Add shipped cases this database has never seen. A seed case an editor deleted stays deleted."""
        key = lambda t, q, p: f"{t}|{p or ''}|{q}"  # noqa: E731
        with self.conn() as c:
            row = c.one("SELECT value FROM app_settings WHERE key='eval_seeded'")
            if row:
                seen = set(json.loads(row["value"]))
            else:                       # older databases: everything already seeded counts as seen
                seen = {key(r["type"], r["question"], r["prev"]) for r in c.all("SELECT type, question, prev FROM eval_cases WHERE source='seed'")}
            added = 0
            for k in cases:
                kk = key(k["type"], k["q"], k.get("prev"))
                if kk in seen:
                    continue
                c.x("INSERT INTO eval_cases(type,question,prev,gold_answer,gold_entry_id,system,source,created) "
                    "VALUES (:ty,:q,:p,:ga,:ge,:s,'seed',:t)", ty=k["type"], q=k["q"], p=k.get("prev"), ga=k.get("gold_answer"),
                    ge=k.get("gold_entry_id"), s=k.get("system"), t=time.time())
                seen.add(kk)
                added += 1
            self._put_setting(c, "eval_seeded", sorted(seen))
        return added

    def add_eval_case(self, type_: str, question: str, by: int, gold_entry_id: str | None = None, prev: str | None = None) -> int:
        if type_ not in ("answer", "clarify", "not_found", "followup", "injection", "typo", "long", "intent", "personal", "multi"):
            raise ValueError("نوع حالة غير معروف")
        with self.conn() as c:
            cid = c.val("INSERT INTO eval_cases(type,question,prev,gold_entry_id,source,created) VALUES (:ty,:q,:p,:g,'dashboard',:t) RETURNING id",
                        ty=type_, q=question, p=prev, g=gold_entry_id, t=time.time())
        self.audit(by, "eval.case_add", {"id": cid, "type": type_})
        return cid

    def delete_eval_case(self, cid: int, by: int):
        with self.conn() as c:
            c.x("DELETE FROM eval_cases WHERE id=:i", i=cid)
        self.audit(by, "eval.case_delete", {"id": cid})

    def save_eval_run(self, metrics: dict, failures: list, settings: dict, kb_version: int, by) -> int:
        with self.conn() as c:
            return c.val("INSERT INTO eval_runs(at,metrics,failures,settings,kb_version,by_user) VALUES (:a,:m,:f,:s,:k,:b) RETURNING id",
                         a=time.time(), m=json.dumps(metrics, ensure_ascii=False), f=json.dumps(failures, ensure_ascii=False),
                         s=json.dumps(settings, ensure_ascii=False), k=kb_version, b=by)

    def eval_runs(self, limit=30):
        with self.conn() as c:
            rows = c.all("SELECT * FROM eval_runs ORDER BY id DESC LIMIT :n", n=limit)
        for r in rows:
            for k in ("metrics", "failures", "settings"):
                r[k] = json.loads(r[k])
        return rows

    # ------------------------------------------------------------------ training data source
    def rated_answers(self) -> list[dict]:
        with self.conn() as c:
            live = c.all(
                f"SELECT {self._Q} AS question, m.text AS answer, m.kb_ids, ar.value, ar.reason, m.id AS message_id, "  # nosec B608
                "(SELECT r.entry_id FROM review_items r WHERE r.message_id=m.id AND r.status='resolved') AS corrected_entry "
                "FROM answer_ratings ar JOIN messages m ON m.id=ar.message_id")
            archived = [r | {"message_id": None, "corrected_entry": None}
                        for r in c.all("SELECT question, answer, kb_ids, value, reason FROM rating_archive")]
        for r in live + archived:
            r["kb_ids"] = json.loads(r["kb_ids"] or "[]")
        return live + archived

    # ------------------------------------------------------------------ retention
    def purge(self, days: int, archive_days: int = 0) -> int:
        """Delete conversations older than `days`; rated answers survive without identity in the archive,
        itself trimmed after `archive_days` (0 keeps it)."""
        cutoff = time.time() - days * 86400
        with self.conn() as c:
            old = [r["id"] for r in c.all("SELECT id FROM conversations WHERE created<:c", c=cutoff)]
            for cid in old:
                # keep the rated Q&A for training, without any user identity
                c.x("INSERT INTO rating_archive(question,answer,system,kb_ids,value,reason,created) "
                    f"SELECT {self._Q}, m.text, m.system, m.kb_ids, r.value, r.reason, r.created "  # nosec B608 - constant
                    "FROM answer_ratings r JOIN messages m ON m.id=r.message_id WHERE m.conversation_id=:c", c=cid)
                sub = "SELECT id FROM messages WHERE conversation_id=:c"
                c.x(f"DELETE FROM review_items WHERE message_id IN ({sub})", c=cid)    # nosec B608 - constant
                c.x(f"DELETE FROM answer_ratings WHERE message_id IN ({sub})", c=cid)  # nosec B608 - constant
                c.x("DELETE FROM session_ratings WHERE conversation_id=:c", c=cid)
                c.x("DELETE FROM messages WHERE conversation_id=:c", c=cid)
                c.x("DELETE FROM conversations WHERE id=:c", c=cid)
            c.x("DELETE FROM sessions WHERE expires<:t", t=time.time())
            # visitors left with no conversation and no live session carry nothing worth keeping
            c.x("DELETE FROM users WHERE role=:v AND id NOT IN (SELECT user_id FROM conversations) "
                "AND id NOT IN (SELECT user_id FROM sessions)", v=VISITOR)
            if archive_days > 0:
                c.x("DELETE FROM rating_archive WHERE created<:c", c=time.time() - archive_days * 86400)
        return len(old)
