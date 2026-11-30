import dataclasses
import types
from urllib.parse import quote

import pytest

from fatin.auth import AuthError, HeaderAuth, LdapAuth
from tests.conftest import make_engine
from tests.helpers import PW, client

DIRECTORY = {
    "ahmed": ("Secret-1", "أحمد", ["CN=Fatin-Users,OU=Groups,DC=org", "CN=Other,DC=org"]),
    "sara": ("Secret-2", "سارة", ["CN=Fatin-Users,OU=Groups,DC=org", "CN=Fatin-Editors,OU=Groups,DC=org"]),
    "boss": ("Secret-3", "المشرف", ["CN=Fatin-Users,DC=org", "CN=Fatin-Admins,DC=org"]),
    "outsider": ("Secret-4", "خارجي", ["CN=Other,DC=org"]),
}


def fake_ldap(down=False):
    m = types.SimpleNamespace(NONE="NONE")
    m.Server = lambda *a, **k: "server"
    m.Tls = lambda **k: None

    class Connection:
        def __init__(self, server, user, password, auto_bind, receive_timeout):
            if down:
                raise OSError("unreachable")
            name = user.split(",")[0].replace("uid=", "")
            if name not in DIRECTORY or DIRECTORY[name][0] != password:
                raise ValueError("invalidCredentials")
            self.name, self.entries = name, []

        def search(self, base, flt, attributes):
            _, display, groups = DIRECTORY[self.name]
            self.entries = [types.SimpleNamespace(displayName=display, memberOf=groups)]

        def unbind(self):
            pass
    m.Connection = Connection
    return m


def ldap_cfg(engine, **over):
    return dataclasses.replace(engine.cfg, auth="ldap", ldap_url="ldaps://dc.org", ldap_user_dn="uid={username},dc=org",
                               ldap_base_dn="dc=org", ldap_required_group="Fatin-Users", ldap_editor_group="Fatin-Editors",
                               ldap_admin_group="Fatin-Admins", **over)


def test_ldap_roles_and_required_group(engine):
    a = LdapAuth(ldap_cfg(engine), engine.store, fake_ldap())
    for name, role in (("ahmed", "user"), ("sara", "editor"), ("boss", "admin")):
        u = engine.store.user_for(a.login(name, DIRECTORY[name][0]))
        assert u["username"] == name and u["role"] == role and u["display_name"] == DIRECTORY[name][1]
    with pytest.raises(AuthError, match="مجموعة"):
        a.login("outsider", "Secret-4")
    for bad in (("ahmed", "wrong"), ("ahmed", ""), ("ah*med", "Secret-1"), ("x)(uid=*", "y")):
        with pytest.raises(AuthError):
            a.login(*bad)


def test_ldap_deactivated_user_is_refused(engine):
    a = LdapAuth(ldap_cfg(engine), engine.store, fake_ldap())
    a.login("ahmed", "Secret-1")
    uid = next(u["id"] for u in engine.store.list_users() if u["username"] == "ahmed")
    admin = engine.store.create_user("root", "root", PW, "admin")
    engine.store.update_user(uid, admin, active=False)
    with pytest.raises(AuthError, match="موقوف"):
        a.login("ahmed", "Secret-1")


def test_ldap_break_glass_local_admin(engine):
    engine.store.create_user("root", "root", PW, "admin")
    down = LdapAuth(ldap_cfg(engine, local_admin_fallback=True), engine.store, fake_ldap(down=True))
    assert engine.store.user_for(down.login("root", PW))["role"] == "admin"
    strict = LdapAuth(ldap_cfg(engine, local_admin_fallback=False), engine.store, fake_ldap(down=True))
    with pytest.raises(AuthError):
        strict.login("root", PW)


def test_ldap_login_through_api(store):
    eng = make_engine(store)
    c = client(eng, LdapAuth(ldap_cfg(eng), store, fake_ldap()))
    assert c.post("/api/login", json={"username": "sara", "password": "Secret-2"}, headers={"X-Fatin": "1"}).status_code == 200
    assert c.get("/api/me").json()["role"] == "editor"
    assert c.get("/api/admin/overview").status_code == 200


def test_header_sso_only_from_trusted_proxy(store):
    eng = make_engine(store)
    cfg = dataclasses.replace(eng.cfg, auth="header", trusted_proxies=("testclient",))
    hdr = {"X-Remote-User": "ORG\\Khalid", "X-Remote-Name": quote("خالد")}   # headers are ASCII: proxies percent-encode
    c = client(eng, HeaderAuth(cfg, store))
    me = c.get("/api/me", headers=hdr).json()
    assert me["authenticated"] and me["username"] == "khalid" and me["display_name"] == "خالد"
    assert c.get("/api/systems", headers=hdr).status_code == 200
    untrusted = client(eng, HeaderAuth(dataclasses.replace(cfg, trusted_proxies=("10.0.0.5",)), store))
    assert untrusted.get("/api/me", headers=hdr).json()["authenticated"] is False
    assert untrusted.get("/api/systems", headers=hdr).status_code == 401
