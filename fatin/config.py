"""Deployment settings, read once from the environment (or a .env file).

Values that administrators tune while the system runs (thresholds, chat model, welcome text)
live in the database instead; see fatin.tuning.
"""
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


_load_dotenv(ROOT / ".env")


def _env(name, default, cast=str):
    v = os.environ.get(name)
    if v in (None, ""):
        return default
    if cast is bool:
        return v.strip().lower() in ("1", "true", "yes", "on")
    return cast(v)


def _list(name):
    return [x.strip().lower() for x in _env(name, "").split(",") if x.strip()]


@dataclass(frozen=True)
class Settings:
    # storage
    data_dir: Path = field(default_factory=lambda: Path(_env("FATIN_DATA_DIR", str(ROOT / "data"))))
    database_url: str = field(default_factory=lambda: _env("FATIN_DATABASE_URL", ""))
    tz_offset_hours: float = field(default_factory=lambda: _env("FATIN_TZ_OFFSET_HOURS", 3.0, float))

    # web server
    host: str = field(default_factory=lambda: _env("FATIN_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: _env("FATIN_PORT", 8000, int))
    workers: int = field(default_factory=lambda: _env("FATIN_WORKERS", 1, int))
    secure_cookies: bool = field(default_factory=lambda: _env("FATIN_SECURE_COOKIES", False, bool))
    trusted_proxies: list = field(default_factory=lambda: _list("FATIN_TRUSTED_PROXIES"))

    # model server: "ollama" (pilot) or "openai" (vLLM, llama.cpp server, TGI ... on the internal servers)
    provider: str = field(default_factory=lambda: _env("FATIN_PROVIDER", "ollama"))
    model_url: str = field(default_factory=lambda: _env("FATIN_MODEL_URL", _env("FATIN_OLLAMA_URL", "http://127.0.0.1:11434")))
    model_api_key: str = field(default_factory=lambda: _env("FATIN_MODEL_API_KEY", ""))
    chat_model: str = field(default_factory=lambda: _env("FATIN_CHAT_MODEL", "qwen3:8b"))
    embed_url: str = field(default_factory=lambda: _env("FATIN_EMBED_URL", ""))   # empty: the model server
    embed_model: str = field(default_factory=lambda: _env("FATIN_EMBED_MODEL", "bge-m3"))
    llm_timeout: float = field(default_factory=lambda: _env("FATIN_LLM_TIMEOUT", 180.0, float))
    use_embeddings: bool = field(default_factory=lambda: _env("FATIN_USE_EMBEDDINGS", True, bool))
    max_concurrent_generations: int = field(default_factory=lambda: _env("FATIN_MAX_CONCURRENT", 4, int))
    queue_wait_seconds: float = field(default_factory=lambda: _env("FATIN_QUEUE_WAIT", 20.0, float))
    # speed (R10): the answer's length cap, the context window, how long Ollama keeps the model loaded,
    # stored answers short enough to show as they are (no model call), and remembered phrasings
    max_tokens: int = field(default_factory=lambda: _env("FATIN_MAX_TOKENS", 450, int))
    num_ctx: int = field(default_factory=lambda: _env("FATIN_NUM_CTX", 4096, int))
    keep_alive: str = field(default_factory=lambda: _env("FATIN_KEEP_ALIVE", "30m"))
    direct_max_chars: int = field(default_factory=lambda: _env("FATIN_DIRECT_MAX_CHARS", 160, int))
    phrase_cache: int = field(default_factory=lambda: _env("FATIN_PHRASE_CACHE", 2000, int))

    # defaults for the tunable values (an administrator can override them from the dashboard)
    use_llm: bool = field(default_factory=lambda: _env("FATIN_USE_LLM", True, bool))
    min_cover: float = field(default_factory=lambda: _env("FATIN_MIN_COVER", 0.34, float))
    min_semantic: float = field(default_factory=lambda: _env("FATIN_MIN_SEMANTIC", 0.55, float))
    confident_cover: float = field(default_factory=lambda: _env("FATIN_CONFIDENT_COVER", 0.6, float))

    # employees: inside the internal portal they are already signed in, so the chat asks for no login;
    # each browser gets an anonymous visitor session. The dashboard always requires a staff sign-in.
    public_chat: bool = field(default_factory=lambda: _env("FATIN_PUBLIC_CHAT", True, bool))
    visitor_days: int = field(default_factory=lambda: _env("FATIN_VISITOR_DAYS", 30, int))
    visitors_per_source_hour: int = field(default_factory=lambda: _env("FATIN_VISITORS_PER_SOURCE_HOUR", 200, int))
    # embedding in the portal: the portal's origins allowed to show Fatin in a frame, e.g. "https://portal.example.gov.sa"
    frame_ancestors: str = field(default_factory=lambda: _env("FATIN_FRAME_ANCESTORS", ""))
    # strict when Fatin and the portal share a site (same parent domain); none for a cross-site frame (needs HTTPS)
    cookie_samesite: str = field(default_factory=lambda: _env("FATIN_COOKIE_SAMESITE", "strict"))

    # staff sign-in (dashboard; also the chat when FATIN_PUBLIC_CHAT=0): local | ldap | header
    auth: str = field(default_factory=lambda: _env("FATIN_AUTH", "local"))
    ldap_url: str = field(default_factory=lambda: _env("FATIN_LDAP_URL", ""))
    ldap_user_dn: str = field(default_factory=lambda: _env("FATIN_LDAP_USER_DN", ""))     # e.g. {username}@corp.local
    ldap_base_dn: str = field(default_factory=lambda: _env("FATIN_LDAP_BASE_DN", ""))
    ldap_user_filter: str = field(default_factory=lambda: _env("FATIN_LDAP_FILTER", "(sAMAccountName={username})"))
    ldap_required_group: str = field(default_factory=lambda: _env("FATIN_LDAP_REQUIRED_GROUP", ""))
    ldap_editor_group: str = field(default_factory=lambda: _env("FATIN_LDAP_EDITOR_GROUP", ""))
    ldap_admin_group: str = field(default_factory=lambda: _env("FATIN_LDAP_ADMIN_GROUP", ""))
    ldap_ca_file: str = field(default_factory=lambda: _env("FATIN_LDAP_CA_FILE", ""))
    header_user: str = field(default_factory=lambda: _env("FATIN_HEADER_USER", "X-Remote-User"))
    header_name: str = field(default_factory=lambda: _env("FATIN_HEADER_NAME", "X-Remote-Name"))
    header_category: str = field(default_factory=lambda: _env("FATIN_HEADER_CATEGORY", "X-Remote-Category"))      # ضابط | فرد | مدني
    header_department: str = field(default_factory=lambda: _env("FATIN_HEADER_DEPARTMENT", "X-Remote-Department"))
    header_secret: str = field(default_factory=lambda: _env("FATIN_HEADER_SECRET", ""))   # sent by the proxy only
    local_admin_fallback: bool = field(default_factory=lambda: _env("FATIN_LOCAL_ADMIN_FALLBACK", True, bool))

    # limits and retention
    max_question_chars: int = field(default_factory=lambda: _env("FATIN_MAX_QUESTION", 1000, int))
    rate_limit_per_minute: int = field(default_factory=lambda: _env("FATIN_RATE_LIMIT", 12, int))
    session_hours: int = field(default_factory=lambda: _env("FATIN_SESSION_HOURS", 12, int))
    session_idle_minutes: int = field(default_factory=lambda: _env("FATIN_SESSION_IDLE_MINUTES", 30, int))  # 0 = off
    max_failed_logins_per_source: int = field(default_factory=lambda: _env("FATIN_MAX_FAILED_PER_SOURCE", 30, int))
    retention_days: int = field(default_factory=lambda: _env("FATIN_RETENTION_DAYS", 180, int))
    archive_days: int = field(default_factory=lambda: _env("FATIN_ARCHIVE_DAYS", 0, int))   # 0 = keep anonymous ratings
    reload_check_seconds: float = field(default_factory=lambda: _env("FATIN_RELOAD_CHECK", 10.0, float))

    @property
    def build_dir(self) -> Path:
        return self.data_dir / "build"

    @property
    def db_url(self) -> str:
        return self.database_url or f"sqlite:///{self.data_dir / 'fatin.db'}"

    @property
    def tz_offset_seconds(self) -> int:
        return int(self.tz_offset_hours * 3600)


settings = Settings()
