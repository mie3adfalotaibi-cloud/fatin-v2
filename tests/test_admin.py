import json
import time

from fatin.training import export
from tests.helpers import H, ask, client, login

Q = "ما المدة الدنيا للترقية من نقيب إلى رائد؟"


def staff(engine, role="editor", name=None):
    return login(client(engine), engine.store, name or role, role)


def test_roles_guard_the_dashboard(engine):
    user = login(client(engine), engine.store, "emp")
    assert user.get("/api/admin/overview").status_code == 403
    ed = staff(engine, "editor")
    assert ed.get("/api/admin/overview").status_code == 200
    for path in ("/api/admin/users", "/api/admin/audit"):
        assert ed.get(path).status_code == 403
    assert ed.post("/api/admin/settings", json={"min_cover": 0.4}, headers=H).status_code == 403
    assert ed.post("/api/admin/training/export", headers=H).status_code == 403
    assert staff(engine, "admin").get("/api/admin/users").status_code == 200


def test_overview_counts_usage(engine):
    c = login(client(engine), engine.store, "emp")
    r = ask(c, Q)
    c.post("/api/rate", json={"message_id": r["meta"]["message_id"], "value": "down", "reason": "ناقصة"}, headers=H)
    ask(c, "كيف الطقس في الرياض اليوم؟")
    ov = staff(engine).get("/api/admin/overview?days=7").json()
    k = ov["kpis"]
    assert k["questions"] == 2 and k["answers"] == 1 and k["not_found"] == 1
    assert k["rated"] == 1 and k["helpful_pct"] == 0 and k["open_reviews"] == 1 and k["open_gaps"] == 1
    assert ov["reasons"] == [{"reason": "ناقصة", "n": 1}]
    assert ov["daily"] and ov["system"]["entries"] == 4810
    h = staff(engine, "editor", "ed2").get("/api/admin/health").json()
    assert h["database"] is True and h["model"]["server"] is True


def test_review_loop_corrects_the_answer(engine):
    emp = login(client(engine), engine.store, "emp")
    r = ask(emp, Q)
    emp.post("/api/rate", json={"message_id": r["meta"]["message_id"], "value": "down", "reason": "غير صحيحة"}, headers=H)
    ed = staff(engine)
    queue = ed.get("/api/admin/reviews?kind=rating").json()
    assert len(queue) == 1 and queue[0]["question"] == Q and queue[0]["sources"]
    item, eid = queue[0], queue[0]["sources"][0]["id"]
    fixed = "المدة الدنيا للترقية من رتبة نقيب إلى رتبة رائد ست سنوات كاملة."
    res = ed.post(f"/api/admin/reviews/{item['id']}/resolve",
                  json={"action": "edit_entry", "entry_id": eid, "answer": fixed, "add_to_eval": True}, headers=H)
    assert res.status_code == 200
    assert ed.get("/api/admin/reviews?kind=rating").json() == []
    assert ed.get("/api/admin/reviews?kind=rating&status=resolved").json()[0]["entry_id"] == eid
    entry = ed.get(f"/api/admin/kb/{eid}").json()
    assert entry["answer"] == fixed and entry["source"] == "admin" and entry["history"]
    assert "ست سنوات كاملة" in ask(emp, Q)["text"]                     # employees get the fix at once
    assert any(c["question"] == Q and c["source"] != "seed" for c in ed.get("/api/admin/eval/cases").json())
    again = ed.post(f"/api/admin/reviews/{item['id']}/resolve", json={"action": "dismiss"}, headers=H)
    assert again.status_code == 404


def test_gap_becomes_new_entry(engine):
    emp = login(client(engine), engine.store, "emp")
    q = "هل يوجد نادي رياضي للموظفين داخل المقر الرئيسي؟"
    assert ask(emp, q)["meta"]["kind"] == "not_found"
    ed = staff(engine)
    gap = ed.get("/api/admin/reviews?kind=gap").json()[0]
    system = engine.current().kb.systems[0]
    res = ed.post(f"/api/admin/reviews/{gap['id']}/resolve",
                  json={"action": "new_entry", "system": system, "answer": "نعم، يصرف بدل السكن وفق اللائحة المعتمدة."},
                  headers=H).json()
    assert res["entry_id"].startswith("KA-")
    again = ask(emp, q)
    assert again["meta"]["kind"] == "answer" and again["meta"]["source"]["id"] == res["entry_id"]


def test_kb_crud_history_and_status(engine):
    ed = staff(engine)
    system = engine.current().kb.systems[1]
    eid = ed.post("/api/admin/kb", json={"system": system, "question": "ما رمز نموذج طلب الإجازة الاضطرارية الإلكتروني؟",
                                         "answer": "النموذج رقم ط-12 في البوابة."}, headers=H).json()["id"]
    assert ed.get(f"/api/admin/kb?q=الاضطرارية الإلكتروني").json()["rows"][0]["id"] == eid
    assert ed.post(f"/api/admin/kb/{eid}", json={"answer": "النموذج ط-14 في البوابة.", "note": "تحديث"}, headers=H).status_code == 200
    e = ed.get(f"/api/admin/kb/{eid}").json()
    assert e["version"] == 2 and e["history"][0]["snapshot"]["answer"] == "النموذج رقم ط-12 في البوابة."
    assert ed.post(f"/api/admin/kb/{eid}", json={"status": "disabled"}, headers=H).status_code == 200
    assert eid not in engine.current().kb.by_id
    assert ed.post(f"/api/admin/kb/{eid}", json={"status": "bogus"}, headers=H).status_code == 422
    assert ed.post("/api/admin/kb/KB-nothere", json={"answer": "x y z"}, headers=H).status_code == 404


def test_approve_clears_flags(engine):
    ed = staff(engine)
    rows = ed.get("/api/admin/kb?flag=unstated").json()["rows"]
    assert rows
    eid = rows[0]["id"]
    assert ed.post(f"/api/admin/kb/{eid}/approve", headers=H).status_code == 200
    assert ed.get(f"/api/admin/kb/{eid}").json()["flags"] == []
    assert "unstated" not in engine.current().kb.entries[engine.current().kb.by_id[eid]].flags
    csv = ed.get("/api/admin/kb-review.csv")
    assert csv.status_code == 200 and csv.text.startswith("﻿id,")


def test_suggestions_and_systems(engine):
    ed = staff(engine)
    kb = engine.current().kb
    s = 2
    name = kb.systems[s]
    ids = [e.id for e in kb.entries if e.system == s][:5][::-1]
    assert ed.post(f"/api/admin/systems/{name}/suggestions", json={"entry_ids": ids}, headers=H).status_code == 200
    kb2 = engine.current().kb
    assert [kb2.entries[i].id for i in kb2.suggested[s]] == ids
    foreign = next(e.id for e in kb.entries if e.system != s)
    assert ed.post(f"/api/admin/systems/{name}/suggestions", json={"entry_ids": [foreign]}, headers=H).status_code == 422
    assert ed.post(f"/api/admin/systems/{name}", json={"description": "وصف"}, headers=H).status_code == 200
    row = next(r for r in ed.get("/api/admin/systems").json() if r["name"] == name)
    assert row["description"] == "وصف" and len(row["suggested"]) == 5


def test_preview_does_not_store(engine):
    ed = staff(engine)
    before = engine.store.overview(1)["kpis"]["questions"]
    p = ed.post("/api/admin/preview", json={"question": Q}, headers=H).json()
    assert p["kind"] == "answer" and p["main"] and p["hits"] and "score" in p["hits"][0]
    assert engine.store.overview(1)["kpis"]["questions"] == before


def test_settings_validation_and_effect(engine):
    ad = staff(engine, "admin")
    assert ad.post("/api/admin/settings", json={"min_cover": 3}, headers=H).status_code == 422
    assert ad.post("/api/admin/settings", json={"unknown": 1}, headers=H).status_code == 422
    r = ad.post("/api/admin/settings", json={"use_llm": False, "welcome": "مرحباً بكم في فطين"}, headers=H)
    assert r.status_code == 200 and r.json()["tuning"]["use_llm"] is False
    emp = login(client(engine), engine.store, "emp")
    assert emp.get("/api/me").json()["welcome"] == "مرحباً بكم في فطين"
    calls = len(engine.provider.calls)
    assert "ست سنوات" in ask(emp, Q)["text"] and len(engine.provider.calls) == calls   # no model call
    assert "other-model" in ad.get("/api/admin/settings").json()["available_models"]


def test_user_management(engine):
    ad = staff(engine, "admin")
    me = next(u for u in ad.get("/api/admin/users").json() if u["username"] == "admin")
    uid = ad.post("/api/admin/users", json={"username": "new.emp", "display_name": "موظف", "password": "Strong-pass-456",
                                            "role": "editor"}, headers=H).json()["id"]
    assert ad.post("/api/admin/users", json={"username": "bad name!", "password": "Strong-pass-456"}, headers=H).status_code == 422
    assert ad.post(f"/api/admin/users/{uid}", json={"active": False}, headers=H).status_code == 200
    r = client(engine).post("/api/login", json={"username": "new.emp", "password": "Strong-pass-456"}, headers=H)
    assert r.status_code == 401
    assert ad.post(f"/api/admin/users/{me['id']}", json={"role": "user"}, headers=H).status_code == 422
    actions = {a["action"] for a in ad.get("/api/admin/audit").json()}
    assert {"user.create", "user.update"} <= actions


def test_eval_run_is_stored(engine):
    ed = staff(engine)
    assert len(ed.get("/api/admin/eval/cases").json()) >= 50
    assert ed.post("/api/admin/eval/run", json={}, headers=H).json()["started"]
    assert ed.post("/api/admin/eval/run", json={}, headers=H).status_code == 409
    for _ in range(300):
        data = ed.get("/api/admin/eval/runs").json()
        if not data["running"] and data["runs"]:
            break
        time.sleep(0.2)
    run = data["runs"][0]
    assert run["metrics"]["recall@5"] > 0.6 and run["metrics"]["not_found_rate"] >= 0.9


def test_training_export(engine, tmp_path):
    emp = login(client(engine), engine.store, "emp")
    r = ask(emp, Q)
    emp.post("/api/rate", json={"message_id": r["meta"]["message_id"], "value": "down", "reason": "غير صحيحة"}, headers=H)
    ed = staff(engine)
    item = ed.get("/api/admin/reviews?kind=rating").json()[0]
    ed.post(f"/api/admin/reviews/{item['id']}/resolve",
            json={"action": "edit_entry", "entry_id": item["sources"][0]["id"],
                  "answer": "المدة ست سنوات كاملة في رتبة نقيب."}, headers=H)
    m = export(engine, tmp_path, negatives=20)
    assert m["dpo_pairs"] == 1 and m["train"] > 3000 and m["skipped_unreviewed"] > 0
    out = tmp_path / m["path"].split("/")[-1]
    first = json.loads((out / "sft_train.jsonl").read_text(encoding="utf-8").splitlines()[0])["messages"]
    assert [x["role"] for x in first] == ["system", "user", "assistant"]
    pair = json.loads((out / "dpo.jsonl").read_text(encoding="utf-8"))
    assert pair["chosen"] == "المدة ست سنوات كاملة في رتبة نقيب." and pair["rejected"]


def test_concurrent_edits_are_refused_not_lost(engine):
    a, b = staff(engine, "editor", "ed-a"), staff(engine, "editor", "ed-b")
    eid = engine.current().kb.entries[5].id
    v = a.get(f"/api/admin/kb/{eid}").json()["version"]
    assert a.post(f"/api/admin/kb/{eid}", json={"answer": "تعديل المحرر الأول", "version": v}, headers=H).status_code == 200
    r = b.post(f"/api/admin/kb/{eid}", json={"answer": "تعديل دون رؤية الأول", "version": v}, headers=H)
    assert r.status_code == 409 and "شخص آخر" in r.json()["detail"]
    assert engine.store.kb_get(eid)["answer"] == "تعديل المحرر الأول"


def test_retention_runs_once_a_day(engine):
    store = engine.store
    uid = store.create_user("old", "o", "Strong-pass-123")
    cid = store.new_conversation(uid)
    store.add_message(cid, "user", "سؤال قديم")
    with store.conn() as c:
        c.x("UPDATE conversations SET created=:t", t=time.time() - 400 * 86400)
    assert engine.maybe_purge(every_seconds=0) == 1
    assert engine.maybe_purge() is None                    # already done today


def test_new_seed_cases_reach_existing_databases(engine):
    store = engine.store
    from fatin.evaluation import seed_cases
    from fatin.config import ROOT
    seed_cases(store, ROOT / "eval" / "eval_set.jsonl")
    n = len(store.eval_cases())
    cid = store.eval_cases()[0]["id"]
    store.delete_eval_case(cid, None)
    seed_cases(store, ROOT / "eval" / "eval_set.jsonl")     # a deleted seed case stays deleted
    assert len(store.eval_cases()) == n - 1
    assert store.seed_eval_cases([{"type": "not_found", "q": "حالة جديدة تماماً"}]) == 1
