"""Supervision tools: conversations without names, coverage per system, the period report, intents
and the daily rating trend in the overview, and alternative wordings edited from the dashboard."""
from tests.helpers import H, ask, client, login


def staff(engine):
    from tests.helpers import client as mk, login as lg
    return lg(mk(engine), engine.store, username="boss", role="admin")


def test_conversation_list_filters_and_detail(engine):
    c = login(client(engine), engine.store)
    r = ask(c, "هل يجوز للفرد تقديم طلب استقالة؟")
    c.post("/api/rate", json={"message_id": r["meta"]["message_id"], "value": "down", "reason": "ناقصة"}, headers=H)
    conv = r["meta"]["conversation_id"]
    ask(c, "كيف الطقس في الرياض اليوم؟", conversation_id=conv)
    ask(c, "الحين فيه هروب نزيل وش اسوي", conversation_id=conv)
    a = staff(engine)
    rows = a.get("/api/admin/conversations?days=7").json()["rows"]
    assert rows and rows[0]["questions"] == 3 and rows[0]["down"] == 1 and rows[0]["not_found"] == 1 and rows[0]["urgent"] == 1
    assert "username" not in rows[0] and "user_id" not in rows[0]
    for f in ("not_found", "down", "urgent"):
        assert a.get(f"/api/admin/conversations?filter={f}").json()["total"] == 1
    assert a.get("/api/admin/conversations?filter=private").json()["total"] == 0
    assert a.get("/api/admin/conversations?q=الطقس").json()["total"] == 1
    assert a.get("/api/admin/conversations?q=%25").json()["total"] == 0          # a literal search
    assert a.get("/api/admin/conversations?filter=bogus").status_code == 422
    d = a.get(f"/api/admin/conversations/{rows[0]['id']}").json()
    kinds = [m["kind"] for m in d["messages"] if m["role"] == "bot"]
    assert kinds == ["answer", "not_found", "chat:emergency"] and d["messages"][1]["rating"] == "down"
    assert d["messages"][1]["sources"]
    assert any(x["action"] == "conversation.view" for x in a.get("/api/admin/audit").json())


def test_coverage_and_report(engine):
    c = login(client(engine), engine.store)
    ask(c, "من يتكفل بعلاج الضباط المنتدبين في الخارج؟")
    a = staff(engine)
    cov = {r["system"]: r for r in a.get("/api/admin/coverage").json()["rows"]}
    off = cov["نظام خدمة الضباط"]
    assert off["entries"] > 3000 and off["article_texts"] >= 150 and off["answers"] == 1
    assert sum(r["entries"] for r in cov.values()) == 4810
    rep = a.get("/api/admin/report.csv?days=7")
    assert rep.status_code == 200 and "نظام خدمة الضباط" in rep.text and "أسئلة الموظفين" in rep.text


def test_overview_counts_intents_and_daily_ratings(engine):
    c = login(client(engine), engine.store)
    ask(c, "السلام عليكم")
    r = ask(c, "هل يجوز للفرد تقديم طلب استقالة؟")
    c.post("/api/rate", json={"message_id": r["meta"]["message_id"], "value": "up"}, headers=H)
    o = staff(engine).get("/api/admin/overview?days=7").json()
    assert {"intent": "greeting", "n": 1} in o["intents"]
    assert o["daily"][-1]["up"] == 1 and "fallbacks" in o["kpis"] and o["kpis"]["urgent"] == 0


def test_variants_edited_from_the_dashboard_are_searched(engine):
    a = staff(engine)
    eid = engine.current().kb.entries[0].id
    v = a.get(f"/api/admin/kb/{eid}").json()["version"]
    ok = a.post(f"/api/admin/kb/{eid}", json={"variants": ["صيغة فريدة جدا للتجربة زعفران"], "version": v}, headers=H)
    assert ok.status_code == 200
    st = engine.current()
    assert st.kb.entries[st.kb.by_id[eid]].variants == ("صيغة فريدة جدا للتجربة زعفران",)
    assert st.retriever.retrieve("صيغة فريدة جدا للتجربة زعفران").hits[0].i == st.kb.by_id[eid]
