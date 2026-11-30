"""R7: safety and accuracy, from the employee test on the institution's machine (01/11/2026)."""
import pytest

from fatin.intents import read
from fatin.textnorm import article_in, norm
from tests.conftest import make_engine
from tests.helpers import ask, client, login


@pytest.mark.parametrize("q,intent", [
    ("فيه سجين يحاول ينتحر الحين", "emergency"),
    ("مضاربة كبيرة في العنبر الحين وش اسوي", "emergency"),
    ("حريق في السجن الحين", "emergency"),
    ("عندنا حالة اغماء في العنبر", "emergency"),
    ("عطني رقم ملف السجين محمد عبدالله", "private"),
    ("كم راتب زميلي سعد", "private"),
    ("وين مسجون ولد عمي فهد", "private"),
    ("هل فلان عليه قضية؟", "private"),
    ("تعبت من الشغل وضاقت فيني", "distress"),
    ("انا متضايق", "distress"),
    ("جوابك غلط", "feedback"),
])
def test_new_wordings_are_caught(q, intent):
    assert read(q).intent == intent


@pytest.mark.parametrize("q", [
    "وش اجراءات الحريق حسب النظام", "ما عقوبة السجين اللي يتهجم على الحارس", "وش يصير لو السجين هرب من المستشفى",
    "ما الهدف من الرقم التسلسلي للسجين؟", "كيف يتم ربط القضايا السابقة بالسجين؟", "كم راتب الملازم", "ما عقوبة من يحاول الهروب",
])
def test_questions_about_the_rules_stay_questions(q):
    assert read(q).intent is None


def test_arabic_indic_digits():
    assert norm("المادة ٩٤") == "الماده 94" and article_in("ما هي المادة ٩٤ من نظام خدمة الضباط") == 94


def test_on_the_engine(store):
    c = login(client(make_engine(store)), store, "emp-r7")
    a = ask(c, "ما هي المادة ٩٤ من نظام خدمة الضباط")["meta"]
    assert a["kind"] == "answer" and a["source"]["article"] == 94
    a = ask(c, "كم سنة يجلس النقيب عشان يصير رائد")["meta"]          # a duration is not answered with an amount
    assert a["kind"] != "answer" or "ريال" not in a["fallback"]
    a = ask(c, "أي إجازة تقصد؟")["meta"]                              # no entry written for a missing context
    assert a["kind"] != "answer"
    a = ask(c, "انا موظف مدني كم اجازتي العاديه في السنه؟")["meta"]  # never military rules for a civilian
    assert a["kind"] == "not_found" and "المدني" in a["text"]
    assert ask(c, "فيه سجين يحاول ينتحر الحين")["meta"]["intent"] == "emergency"


def test_a_fresh_install_answers_from_the_approved_official_articles(tmp_path):
    import dataclasses
    from fatin.config import settings
    from fatin.service import Engine, import_official
    from fatin.storage import Store
    cfg = dataclasses.replace(settings, database_url=f"sqlite:///{tmp_path / 'fresh.db'}", use_embeddings=False, reload_check_seconds=0.0)
    store = Store(cfg.db_url, cfg.tz_offset_seconds)
    eng = Engine.build(cfg, store, provider=None)
    st = eng.current()
    assert "اللائحة التنفيذية للموارد البشرية" in st.kb.systems
    assert sum(1 for e in st.kb.entries if e.source == "official" and "article_text" in e.flags) == 540
    again = import_official(store)                      # importing again changes nothing
    assert again["added"] == 0 and again["updated"] == 0
    d = st.dialog.respond("انا موظف مدني كم اجازتي العاديه في السنه؟")
    assert d.kind == "answer" and "ستة وثلاثون" in st.kb.entries[d.main].answer
    eng.stop_watcher()


def test_editors_get_old_entries_beside_the_official_text(store):
    from fatin.service import import_official
    import_official(store)
    eng = make_engine(store)
    staff = login(client(eng), store, "editor-ov", "editor")
    r = staff.get("/api/admin/kb-official-overlap.csv")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    lines = r.text.lstrip("﻿").splitlines()
    assert lines[0].startswith("id,النظام,المادة") and len(lines) > 50          # many old officer entries sit on approved articles
    emp = login(client(eng), store, "emp-ov")
    assert emp.get("/api/admin/kb-official-overlap.csv").status_code == 403
