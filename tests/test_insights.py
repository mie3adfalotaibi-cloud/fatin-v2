"""Calculators over HTTP and what the dashboard shows about what employees ask."""
import dataclasses
from urllib.parse import quote

from fatin import articles
from fatin.auth import HeaderAuth
from tests.conftest import make_engine
from tests.helpers import H, ask, client, login
from tests.test_calculators import OFFICIAL


def test_calculators_on_amended_articles_are_withheld(store):
    """The prints show amended articles before their amendment: a path resting on one, or on an article not yet
    approved, is not offered. The officer's paths open on their own since the officers' system is all approved
    (latest text from the approved compilation, 02/11/2026), and the retirement paths since the military retirement
    system is all approved (02/11/2026); the individual's promotion and leave still wait for article 8 and 47."""
    from fatin import calculators
    assert ("نظام خدمة الضباط", 18) not in calculators.stale("promotion")
    assert ("نظام الأفراد", 8) in calculators.stale("promotion")
    c = login(client(make_engine(store)), store)
    cat = c.get("/api/calculators").json()["calculators"]
    assert sorted(x["key"] for x in cat) == ["leave", "pension", "promotion", "retirement_age", "service"]
    for x in cat:
        if x["key"] in ("leave", "promotion"):
            assert [o["value"] for o in x["fields"][0]["options"]] == ["officer"]
        if x["key"] == "retirement_age":
            assert [o["value"] for o in x["fields"][0]["options"]] == ["officer", "individual"]
    r = c.post("/api/calculate", json={"key": "leave", "inputs": {"category": "officer", "years": 2, "used": 10}}, headers=H)
    assert r.status_code == 200 and "80" in r.json()["answer"]
    r = c.post("/api/calculate", json={"key": "leave", "inputs": {"category": "individual", "years": 2, "used": 10}}, headers=H)
    assert r.status_code == 422 and "متوقفة" in r.json()["detail"]
    r = c.post("/api/calculate", json={"key": "pension", "inputs": {"salary": 10000, "years": 20, "age": 45, "reason": "request"}},
               headers=H)
    assert r.status_code == 200 and "5,714" in r.json()["answer"]                 # 10000 × 20 ÷ 35


def test_calculator_over_http_cites_the_article_text_when_held(store, monkeypatch):
    from fatin import calculators
    monkeypatch.setattr(calculators, "AMENDED", {})          # as it will be once the latest texts are in
    monkeypatch.setattr(calculators, "REVIEW", set())
    rows = [r for r in articles.read_table(OFFICIAL) if r["النظام"] == "نظام خدمة الضباط" and r["رقم المادة"] == "18"]
    for r in rows:
        r["حالة الاعتماد"] = "معتمد"
    articles.import_rows(store, articles.parse(rows))
    c = login(client(make_engine(store)), store)
    cat = c.get("/api/calculators").json()["calculators"]
    assert {x["key"] for x in cat} == {"promotion", "retirement_age", "pension", "leave"}
    r = c.post("/api/calculate", json={"key": "promotion", "inputs": {"category": "officer", "rank": "رائد", "since": "1443/01/01"}}, headers=H)
    assert r.status_code == 200, r.text
    out = r.json()
    assert "1447/01/01" in out["answer"]
    src = next(s for s in out["sources"] if s["article"] == 18)
    assert src["text"] and "رتبة رائد" in src["text"] and src["official"] is True
    assert not any(s["official"] for s in out["sources"] if s["article"] != 18 and not s["text"])
    bad = c.post("/api/calculate", json={"key": "promotion", "inputs": {"category": "officer", "rank": "رائد", "since": "امس"}}, headers=H)
    assert bad.status_code == 422 and "هجري" in bad.json()["detail"]


def test_insights_show_subjects_ratings_and_calculator_use(store, monkeypatch):
    from fatin import calculators
    monkeypatch.setattr(calculators, "AMENDED", {})
    monkeypatch.setattr(calculators, "REVIEW", set())
    eng = make_engine(store)
    c = login(client(eng), store)
    for q in ("كم مدة الإجازة الاعتيادية للضابط؟", "كم مدة الإجازة الاعتيادية للضابط؟", "متى يستحق الضابط الترقية من نقيب إلى رائد؟"):
        a = ask(c, q)
    c.post("/api/rate", json={"message_id": a["meta"]["message_id"], "value": "up"}, headers=H)
    c.post("/api/calculate", json={"key": "leave", "inputs": {"category": "officer", "years": 2, "used": 10}}, headers=H)
    staff = login(client(eng), store, "editor1", "editor")
    data = staff.get("/api/admin/insights?days=7").json()
    assert data["answers"] >= 3 and data["top"][0]["asked"] >= 2 and data["top"][0]["question"]
    assert any(t["helpful_pct"] == 100 for t in data["top"])
    assert data["calculators"][0]["calc"] == "leave" and data["calculators"][0]["uses"] == 1
    assert data["by_category"].get("unknown", 0) >= 3 and data["identified_users"] == 0
    assert c.get("/api/admin/insights").status_code == 403                 # employees do not see it


def test_portal_category_and_department_reach_the_dashboard(store):
    eng = make_engine(store)
    cfg = dataclasses.replace(eng.cfg, auth="header", trusted_proxies=("testclient",))
    hdr = {"X-Remote-User": "ORG\\saad", "X-Remote-Category": quote("فرد"), "X-Remote-Department": quote("سجون الرياض")}
    c = client(eng, HeaderAuth(cfg, store))
    c.post("/api/chat", json={"question": "كم مدة الإجازة السنوية للفرد؟"}, headers={**H, **hdr})
    with store.conn() as conn:
        row = conn.one("SELECT category, department FROM users WHERE username='saad'")
    assert row == {"category": "individual", "department": "سجون الرياض"}
    assert c.get("/api/me", headers=hdr).json()["category"] == "individual"   # the calculator starts from it
    staff = login(client(eng), store, "editor2", "editor")
    data = staff.get("/api/admin/insights").json()
    assert data["identified_users"] == 1
    if data["answers"]:
        assert data["by_category"].get("individual") and data["by_department"][0]["department"] == "سجون الرياض"
