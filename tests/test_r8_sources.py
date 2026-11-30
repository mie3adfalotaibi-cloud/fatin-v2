"""R8: the institution's approved sources (02/11/2026)."""
import pytest

from fatin.articles import passages
from fatin.service import import_official
from tests.conftest import make_engine


def test_ordinal_items_are_named_by_their_subject():
    text = ("تتحدد الأنواط العسكرية وأوصافها وشروط منحها كما يلي:\n"
            "أولاً: نوط (القيادة): أ- يمنح هذا النوط للعسكريين " + "س" * 300 + "\n"
            "ثالث عشر: نوط (الحج): 1- يمنح للمشاركين في أعمال الحج " + "س" * 300)
    leads = [lead for lead, _ in passages(text)]
    assert leads[0].endswith("نوط (القيادة)") and leads[1].endswith("نوط (الحج)")


@pytest.mark.parametrize("q,piece", [
    ("متى يمنح نوط الخدمة العسكرية", "نوط (الخدمة العسكرية)"),
    ("وش شروط نوط الحج", "نوط (الحج)"),
    ("نوط القيادة لمن يمنح", "نوط (القيادة)"),
])
def test_anwat_items(store, q, piece):
    import_official(store)
    st = make_engine(store).current()
    d = st.dialog.respond(q)
    e = st.kb.entries[d.main] if d.main is not None else None
    assert e and d.kind == "answer" and st.kb.systems[e.system] == "نظام الأنواط العسكرية" and piece in e.question


def test_sourced_entries_lead_and_old_ones_are_marked(store):
    st = make_engine(store).current()
    flags = [f for e in st.kb.entries for f in e.flags]
    assert flags.count("superseded") >= 1 and flags.count("sourced") >= 400


@pytest.mark.parametrize("q,system,piece", [
    ("كم بدل الإعاشة للفرد", "اللائحة التنفيذية لنظام خدمة الأفراد", "(البند 7 من"),
    ("شروط ترقية الفرد من عريف الى وكيل رقيب", "اللائحة التنفيذية لنظام خدمة الأفراد", "من عريف إلى وكيل رقيب"),
    ("كم سن التقاعد للرقيب", "نظام التقاعد", "(المادة 11 من"),
])
def test_individuals_regulation_and_retirement(store, q, system, piece):
    import_official(store)
    st = make_engine(store).current()
    d = st.dialog.respond(q)
    e = st.kb.entries[d.main] if d.main is not None else None
    assert e and d.kind == "answer" and st.kb.systems[e.system] == system and piece in e.question


def test_a_regulation_numbered_by_item_says_item(store):
    from fatin.textnorm import unit
    import_official(store)
    st = make_engine(store).current()
    i = next(i for i, e in enumerate(st.kb.entries) if st.kb.systems[e.system] == "اللائحة التنفيذية لنظام خدمة الأفراد"
             and "article_text" in e.flags and e.article == 12)
    assert st.kb.entries[i].question == "ما هو البند (12) في اللائحة التنفيذية لنظام خدمة الأفراد؟"
    assert st.kb.public_entry(i)["unit"] == "البند" and unit("نظام التقاعد") == "المادة"
