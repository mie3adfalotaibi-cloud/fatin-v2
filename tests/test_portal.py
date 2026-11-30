"""Inside the internal portal: employees are already signed in there, so the chat asks for nothing."""
import time

import pytest

from tests.conftest import make_engine
from tests.helpers import H, PW, ask, client, login

Q = "ما المدة الدنيا للترقية من نقيب إلى رائد؟"


@pytest.fixture
def portal(store):
    return make_engine(store, public_chat=True)


def visit(eng):
    c = client(eng)
    me = c.get("/api/me").json()
    assert me["authenticated"] and me["public"] and me["role"] == "visitor"
    return c


def test_employee_chats_without_signing_in(portal):
    c = visit(portal)
    assert c.get("/api/me").json()["username"] == c.get("/api/me").json()["username"]   # one visitor per browser
    assert len(c.get("/api/systems").json()["systems"]) == 15
    r = ask(c, Q)
    assert "ست سنوات" in r["text"]
    assert c.post("/api/rate", json={"message_id": r["meta"]["message_id"], "value": "up"}, headers=H).status_code == 200


def test_visitors_are_isolated_from_each_other(portal):
    a, b = visit(portal), visit(portal)
    r = ask(a, Q)
    assert b.post("/api/rate", json={"message_id": r["meta"]["message_id"], "value": "down"}, headers=H).status_code == 422
    assert ask(b, Q, conversation_id=r["meta"]["conversation_id"])["meta"]["conversation_id"] != r["meta"]["conversation_id"]


def test_visitor_never_reaches_the_dashboard(portal):
    c = visit(portal)
    for path in ("/api/admin/overview", "/api/admin/users", "/api/admin/kb"):
        assert c.get(path).status_code == 403
    assert c.post("/api/admin/settings", json={"use_llm": False}, headers=H).status_code == 403


def test_staff_sign_in_for_the_dashboard(portal):
    c = visit(portal)
    portal.store.create_user("manager", "مدير", PW, "admin")
    assert c.post("/api/login", json={"username": "manager", "password": PW}, headers=H).status_code == 200
    assert c.get("/api/me").json()["role"] == "admin"
    assert c.get("/api/admin/overview").status_code == 200


def test_visitors_are_not_listed_as_users(portal):
    visit(portal), visit(portal)
    names = [u["username"] for u in portal.store.list_users()]
    assert not any(n.startswith("v-") for n in names)


def test_visitor_sessions_are_long_lived_but_staff_ones_idle_out(store):
    eng = make_engine(store, public_chat=True, session_idle_minutes=30)
    c = visit(eng)
    with store.conn() as cn:
        cn.x("UPDATE sessions SET last_seen=:t", t=time.time() - 3 * 3600)
    assert c.get("/api/me").json()["role"] == "visitor"
    with store.conn() as cn:
        assert cn.val("SELECT COUNT(*) FROM users WHERE role='visitor'") == 1            # the same visitor, not a new one


def test_new_visitors_are_limited_per_source(store):
    eng = make_engine(store, public_chat=True, visitors_per_source_hour=3)
    for _ in range(3):
        visit(eng)
    assert client(eng).get("/api/me").status_code == 429


def test_purge_drops_visitors_with_nothing_left(portal):
    store = portal.store
    visit(portal)
    with store.conn() as c:
        c.x("UPDATE sessions SET expires=:t", t=time.time() - 1)
    store.purge(180)
    with store.conn() as c:
        assert c.val("SELECT COUNT(*) FROM users WHERE role='visitor'") == 0


def test_login_mode_still_requires_sign_in(engine):
    c = client(engine)
    assert c.get("/api/me").json()["authenticated"] is False
    assert c.get("/api/systems").status_code == 401


def test_embedding_in_the_portal_frame(store):
    eng = make_engine(store, public_chat=True, frame_ancestors="https://portal.example.gov.sa http://bad.example",
                      secure_cookies=True, cookie_samesite="none")
    r = client(eng).get("/api/me")
    assert "frame-ancestors https://portal.example.gov.sa;" in r.headers["content-security-policy"]
    assert "bad.example" not in r.headers["content-security-policy"]       # only https origins are accepted
    assert "x-frame-options" not in r.headers
    assert "samesite=none" in r.headers["set-cookie"].lower() and "secure" in r.headers["set-cookie"].lower()
    closed = client(make_engine(store)).get("/")
    assert closed.headers["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in closed.headers["content-security-policy"]


def test_samesite_none_needs_https(store):
    with pytest.raises(RuntimeError):
        client(make_engine(store, cookie_samesite="none", secure_cookies=False))
