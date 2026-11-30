"""Who is the employee? Three ways, chosen by FATIN_AUTH:

local   accounts created in Fatin (pilot, or a break-glass admin)
ldap    the organisation's directory (Active Directory / LDAP): every employee signs in with the
        network account; groups decide who may use Fatin and who edits or administers it
header  single sign-on finished by the reverse proxy (Kerberos/IWA, SAML, OIDC gateway): the proxy
        passes the authenticated user name in a header that Fatin only accepts from trusted proxies
"""
import logging
import time

from .config import Settings
from .storage import Store

log = logging.getLogger("fatin.auth")


class AuthError(Exception):
    pass


GENERIC = "اسم المستخدم أو كلمة المرور غير صحيحة"


class LocalAuth:
    def __init__(self, cfg: Settings, store: Store):
        self.cfg, self.store = cfg, store

    def login(self, username: str, password: str) -> str:
        token, err = self.store.login(username, password, self.cfg.session_hours)
        if not token:
            raise AuthError(err)
        return token


class LdapAuth:
    def __init__(self, cfg: Settings, store: Store, ldap_module=None):
        self.cfg, self.store = cfg, store
        if ldap_module is None:
            import ldap3 as ldap_module  # optional dependency, only needed when FATIN_AUTH=ldap
        self.ldap = ldap_module
        self.local = LocalAuth(cfg, store)

    def _server(self):
        ldap = self.ldap
        tls = None
        if self.cfg.ldap_ca_file:
            import ssl
            tls = ldap.Tls(ca_certs_file=self.cfg.ldap_ca_file, validate=ssl.CERT_REQUIRED)
        return ldap.Server(self.cfg.ldap_url, use_ssl=self.cfg.ldap_url.startswith("ldaps://"), tls=tls, get_info=ldap.NONE,
                           connect_timeout=5)

    def login(self, username: str, password: str) -> str:
        username = username.strip()
        if not username or not password:          # an empty password would be an anonymous bind
            raise AuthError(GENERIC)
        if any(ch in username for ch in "()*\\\0,=+<>;\"#"):
            raise AuthError(GENERIC)
        try:
            return self._ldap_login(username, password)
        except AuthError:
            if self.cfg.local_admin_fallback:
                try:  # break-glass: a local administrator still works if the directory rejects or is down
                    return self.local.login(username, password)
                except AuthError:
                    pass
            raise

    def _ldap_login(self, username: str, password: str) -> str:
        ldap, cfg = self.ldap, self.cfg
        bind_dn = cfg.ldap_user_dn.format(username=username) if cfg.ldap_user_dn else username
        try:
            conn = ldap.Connection(self._server(), user=bind_dn, password=password, auto_bind=True, receive_timeout=10)
        except Exception as exc:
            log.info("ldap bind failed for %s: %s", username, type(exc).__name__)
            raise AuthError(GENERIC)
        try:
            from ldap3.utils.conv import escape_filter_chars
        except ImportError:
            escape_filter_chars = lambda s: s  # noqa: E731 - test doubles
        display, groups = username, []
        if cfg.ldap_base_dn:
            conn.search(cfg.ldap_base_dn, cfg.ldap_user_filter.format(username=escape_filter_chars(username)),
                        attributes=["displayName", "memberOf"])
            if conn.entries:
                e = conn.entries[0]
                display = str(getattr(e, "displayName", "") or username)
                groups = [str(g).lower() for g in (getattr(e, "memberOf", None) or [])]
        conn.unbind()

        def member(group):
            return bool(group) and any(g == group.lower() or g.startswith(f"cn={group.lower()},") for g in groups)

        if cfg.ldap_required_group and not member(cfg.ldap_required_group):
            raise AuthError("حسابك غير مضاف لمجموعة مستخدمي فطين، تواصل مع مسؤول النظام")
        role = "admin" if member(cfg.ldap_admin_group) else "editor" if member(cfg.ldap_editor_group) else "user"
        u = self.store.upsert_external_user(username, display, role)
        if not u["active"]:
            raise AuthError("هذا الحساب موقوف في فطين")
        return self.store.open_session(u["id"], cfg.session_hours)


# what the portal may send for the employee's category, in either language
CATEGORY_WORDS = {"officer": "officer", "ضابط": "officer", "individual": "individual", "فرد": "individual",
                  "enlisted": "individual", "civilian": "civilian", "مدني": "civilian", "موظف مدني": "civilian"}


class HeaderAuth:
    """Trusts the user header only when the request comes from a configured proxy address."""

    def __init__(self, cfg: Settings, store: Store):
        self.cfg, self.store = cfg, store
        self.local = LocalAuth(cfg, store)
        self._cache: dict[str, tuple[float, dict]] = {}

    def login(self, username, password):
        return self.local.login(username, password)    # break-glass local admin only

    TTL = 30          # seconds a resolved user is cached; a suspended account is refused within this

    def user_from_request(self, client_host: str | None, headers) -> dict | None:
        if not self.cfg.trusted_proxies or (client_host or "").lower() not in self.cfg.trusted_proxies:
            return None
        if self.cfg.header_secret:   # defence in depth: the proxy proves itself, not only its address
            import hmac
            if not hmac.compare_digest(headers.get("x-fatin-proxy-secret") or "", self.cfg.header_secret):
                return None
        raw = (headers.get(self.cfg.header_user) or "").strip()
        if not raw:
            return None
        username = raw.split("\\")[-1].split("@")[0].lower()       # DOMAIN\\user or user@domain
        hit = self._cache.get(username)
        if hit and time.time() - hit[0] < self.TTL:
            return hit[1]
        display = _header_text(headers.get(self.cfg.header_name)) or username
        category = CATEGORY_WORDS.get(_header_text(headers.get(self.cfg.header_category)).strip().lower())
        department = _header_text(headers.get(self.cfg.header_department))
        u = self.store.upsert_external_user(username, display, None, category, department)
        if not u["active"]:
            return None
        with self.store.conn() as c:
            row = c.one("SELECT id, username, display_name, role, category FROM users WHERE id=:i", i=u["id"])
        self._cache[username] = (time.time(), row)
        return row


def _header_text(value: str | None) -> str:
    """HTTP headers carry bytes, not Arabic text: accept percent-encoded or raw UTF-8 names from the proxy."""
    if not value:
        return ""
    from urllib.parse import unquote
    if "%" in value:
        value = unquote(value)
    try:
        value = value.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    return value.strip()[:200]


def make_auth(cfg: Settings, store: Store):
    return {"local": LocalAuth, "ldap": LdapAuth, "header": HeaderAuth}[cfg.auth](cfg, store)
