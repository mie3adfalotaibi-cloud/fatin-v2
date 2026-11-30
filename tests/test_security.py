"""Security controls expected of a government deployment (batch 3 of the audit)."""
import dataclasses
import json
import logging
import time
from urllib.parse import quote

import pytest
from sqlalchemy import text

from fatin.auth import HeaderAuth
from fatin.storage import password_problem
from tests.conftest import make_engine
from tests.helpers import H, PW, ask, client, login


def test_password_policy():
    assert password_problem("Short-1")                      # under 12
    assert password_problem("onlyletterslonger")             # no digit
    assert password_problem("fatin-admin-2026", "x")         # common words
    assert password_problem("khalid-secure-99", "khalid")    # contains the user name
    assert password_problem("Gq7-zt4p-Lm2w") is None


def test_audit_log_is_append_only(store):
    store.audit(None, "test.event", {"k": 1})
    for sql in ("UPDATE audit_log SET action='x'", "DELETE FROM audit_log"):
        with pytest.raises(Exception, match="append-only"):
            with store.engine.begin() as c:
                c.execute(text(sql))


def test_security_events_reach_the_siem_log(engine, caplog):
    c = client(engine)
    with caplog.at_level(logging.INFO, logger="fatin.security"):
        c.post("/api/login", json={"username": "nobody", "password": "wrong-pass"}, headers=H)
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.name == "fatin.security"]
    assert any(x["event"] == "login.failed" and x["subject"] == "nobody" and x["ip"] for x in lines)


def test_question_text_never_reaches_the_logs(engine, caplog):
    c = login(client(engine), engine.store)
    secret_q = "سؤال خاص جداً عن ظرفي الصحي والعائلي رقم ٤٤٧"
    with caplog.at_level(logging.DEBUG):
        ask(c, secret_q)
    assert not any("ظرفي الصحي" in r.getMessage() for r in caplog.records)


def test_idle_session_ends(store):
    eng = make_engine(store, session_idle_minutes=30)
    c = login(client(eng), store)
    assert c.get("/api/me").json()["authenticated"]
    with store.conn() as cn:
        cn.x("UPDATE sessions SET last_seen=:t", t=time.time() - 31 * 60)
    assert c.get("/api/me").json()["authenticated"] is False
    with store.conn() as cn:
        assert cn.val("SELECT COUNT(*) FROM sessions") == 0          # the stale session is gone, not just refused


def test_failed_logins_are_limited_per_source(store):
    eng = make_engine(store, max_failed_logins_per_source=5, trusted_proxies=["testclient"])
    c = client(eng)
    store.create_user("victim", "v", PW)
    for i in range(5):                                   # password spraying: a different account each time
        c.post("/api/login", json={"username": f"user{i}", "password": "Spray-pass-2026"},
               headers=H | {"X-Forwarded-For": "10.9.9.9"})
    r = c.post("/api/login", json={"username": "victim", "password": PW}, headers=H | {"X-Forwarded-For": "10.9.9.9"})
    assert r.status_code == 429
    ok = c.post("/api/login", json={"username": "victim", "password": PW}, headers=H | {"X-Forwarded-For": "10.1.1.1"})
    assert ok.status_code == 200                         # another employee's machine is not affected


def test_forwarded_for_is_ignored_from_untrusted_peers(store):
    eng = make_engine(store, max_failed_logins_per_source=3)      # no trusted proxies
    c = client(eng)
    for i in range(3):                                   # an attacker rotating a fake header still counts as one source
        c.post("/api/login", json={"username": f"u{i}", "password": "Spray-pass-2026"},
               headers=H | {"X-Forwarded-For": f"10.0.0.{i}"})
    r = c.post("/api/login", json={"username": "u9", "password": "Spray-pass-2026"}, headers=H | {"X-Forwarded-For": "10.0.0.99"})
    assert r.status_code == 429


def test_header_sso_requires_the_proxy_secret(store):
    eng = make_engine(store)
    cfg = dataclasses.replace(eng.cfg, auth="header", trusted_proxies=["testclient"], header_secret="s3cr3t-proxy-value")
    c = client(eng, HeaderAuth(cfg, store))
    hdr = {"X-Remote-User": "khalid", "X-Remote-Name": quote("خالد")}
    assert c.get("/api/me", headers=hdr).json()["authenticated"] is False
    assert c.get("/api/me", headers=hdr | {"X-Fatin-Proxy-Secret": "wrong"}).json()["authenticated"] is False
    assert c.get("/api/me", headers=hdr | {"X-Fatin-Proxy-Secret": "s3cr3t-proxy-value"}).json()["username"] == "khalid"


def test_suspended_sso_user_is_refused_quickly(store):
    eng = make_engine(store)
    cfg = dataclasses.replace(eng.cfg, auth="header", trusted_proxies=["testclient"])
    auth = HeaderAuth(cfg, store)
    auth.TTL = 0.2
    c = client(eng, auth)
    hdr = {"X-Remote-User": "salem"}
    assert c.get("/api/me", headers=hdr).json()["authenticated"]
    uid = next(u["id"] for u in store.list_users() if u["username"] == "salem")
    admin = store.create_user("root", "r", PW, "admin")
    store.update_user(uid, admin, active=False)
    time.sleep(0.3)
    assert c.get("/api/me", headers=hdr).json()["authenticated"] is False


def test_browser_isolation_headers_and_host_cookie(store):
    eng = make_engine(store, secure_cookies=True)
    c = client(eng)
    store.create_user("emp", "e", PW)
    r = c.post("/api/login", json={"username": "emp", "password": PW}, headers=H)
    assert r.cookies.get("__Host-fatin_session") or "__Host-fatin_session" in r.headers.get("set-cookie", "")
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "secure" in sc and "samesite=strict" in sc and "path=/" in sc and "domain" not in sc
    for h in ("permissions-policy", "cross-origin-opener-policy", "cross-origin-resource-policy", "strict-transport-security"):
        assert h in r.headers


def test_csv_export_neutralises_formulas(engine):
    store = engine.store
    eid = store.kb_search(flag="unstated")["rows"][0]["id"]
    store.kb_update(eid, None, answer="=HYPERLINK(\"http://x\",\"اضغط\")")
    with store.conn() as c:                             # keep it in the export (an answer edit clears flags)
        c.x("UPDATE kb_entries SET flags='[\"unstated\"]' WHERE id=:i", i=eid)
    ed = login(client(engine), store, "ed", "editor")
    body = ed.get("/api/admin/kb-review.csv").text
    assert "'=HYPERLINK" in body and "\n" + eid in body.replace("\r", "")


def test_search_treats_wildcards_literally(store):
    assert store.kb_search("%")["total"] < store.kb_count()
    assert store.kb_search("_")["total"] < store.kb_count()
