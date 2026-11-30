"""Content quality: self-contained answers, an article's own text beside answers drawn from it,
merged wordings of one question, and flags that describe what an entry is surviving edits."""
import json

from fatin.compose import self_contained
from fatin.grounding import check
from fatin.service import model_sources, source_view
from tests.conftest import make_engine
from tests.helpers import ask, client, login


def test_bare_yes_no_becomes_a_sentence():
    assert self_contained("هل يخضع الضابط للقيود العسكرية أثناء الاستيداع؟", "نعم.") == \
        "نعم، يخضع الضابط للقيود العسكرية أثناء الاستيداع."
    assert self_contained("هل يُدفع الراتب بعد انتهاء الستة أشهر؟", "لا.") == "لا، لا يُدفع الراتب بعد انتهاء الستة أشهر."
    assert self_contained("هل يمكن تمديد عمل اللجنة؟", "نعم، بقرار جديد.") == "نعم، يمكن تمديد عمل اللجنة، بقرار جديد."
    assert self_contained("هل يجوز لي الترقية؟", "نعم") == "نعم، يجوز لك الترقية."
    # a nominal question is not turned into a verb it does not have
    assert self_contained("هل فقدان الجنسية سبب للإنهاء؟", "لا").startswith("لا. (جواباً عن:")
    # full answers and non yes/no questions are left exactly as written
    full = "نعم، التوبيخ يُعتبر جزاءً يمكن توقيعه على الجنود وضباط الصف في حالة ارتكابهم مخالفات."
    assert self_contained("هل التوبيخ يُعتبر جزاءً؟", full) == full
    assert self_contained("من يصدر القرار؟", "الوزير.") == "الوزير."


def test_knowledge_base_carries_article_texts_and_variants(built):
    rows = [json.loads(l) for l in (built.build_dir / "kb.jsonl").read_text(encoding="utf-8").splitlines()]
    report = json.loads((built.build_dir / "report.json").read_text(encoding="utf-8"))
    assert report["article_texts"] >= 150 and report["merged_paraphrases"] > 0
    assert sum("article_text" in r["flags"] for r in rows) == report["article_texts"]
    # variants merged from chat_data; packs from kb/sources bring their own (no source rows)
    assert sum(len(r["variants"]) for r in rows if r["source_rows"]) == report["merged_paraphrases"]
    # never merged: one short answer shared by unrelated questions
    assert all(len(r["answer"].split()) >= 4 for r in rows if r["variants"])


def test_answer_shows_the_article_text(engine):
    kb = engine.current().kb
    i = next(n for n, e in enumerate(kb.entries) if e.article == 99 and "article_text" not in e.flags
             and kb.article_of(n) is not None)
    view = source_view(kb, i)
    art = kb.entries[kb.article_of(i)]
    assert view == {"label": "نص المادة 99", "text": art.answer, "article_text": True, "official": False}   # the older data's copy
    d = engine.current().dialog.respond(kb.entries[i].question)
    srcs = model_sources(kb, d)
    assert srcs[0]["primary"] and any(s["article_text"] and s["primary"] for s in srcs)


def test_numbers_from_the_article_text_are_allowed():
    srcs = [{"question": "ما مدة الإجازة؟", "answer": "ثلاثون يوماً.", "primary": True},
            {"question": "ما هي المادة 12؟", "answer": "يستحق الضابط إجازة ثلاثين يوماً، وتمدد خمسة عشر يوماً.", "primary": True,
             "article": 12, "article_text": True},
            {"question": "إجازة أخرى", "answer": "تسعون يوماً.", "primary": False}]
    assert check("مدة الإجازة ثلاثون يوماً، وتمدد خمسة عشر يوماً.", srcs, "ما مدة الإجازة؟") is None
    assert check("مدة الإجازة تسعون يوماً.", srcs, "ما مدة الإجازة؟").startswith("number")   # a neighbour's number


def test_a_merged_wording_finds_its_entry(engine):
    kb, r = engine.current().kb, engine.current().retriever
    i = next(n for n, e in enumerate(kb.entries) if e.variants)
    hits = [h.i for h in r.retrieve(kb.entries[i].variants[0]).hits[:3]]
    assert i in hits


def test_editing_keeps_the_article_text_flag(engine):
    s = engine.store
    eid = next(e.id for e in engine.current().kb.entries if "article_text" in e.flags)
    assert s.kb_update(eid, None, answer="نص معدل للمادة.", variants=["صيغة أخرى للسؤال", " "])
    got = s.kb_get(eid)
    assert got["flags"] == ["article_text"] and got["variants"] == ["صيغة أخرى للسؤال"]
    s.kb_clear_flags(eid, None)
    assert s.kb_get(eid)["flags"] == ["article_text"]


def test_meta_event_carries_label_and_matched_question(engine):
    c = login(client(engine), engine.store)
    r = ask(c, "ما الجهة التي تصادق على التقارير الطبية لعلاج الضباط في الخارج؟")
    m = r["meta"]
    assert m["kind"] == "answer" and m["matched"] and m["source"]["label"].startswith("نص")
