"""R6 answer correctness: no confident answer to a generic or off-topic question, dialect verb forms,
the entry that answers the kind of question asked, a chosen system that never hides a better answer,
and follow-ups that keep their topic."""
import pytest

from fatin.retrieval import qtype
from fatin.textnorm import words
from tests.helpers import ask, client, login


def respond(engine, q, ctx=None, prev=None):
    st = engine.current()
    d = st.dialog.respond(q, ctx, prev)
    e = st.kb.entries[d.main] if d.main is not None else None
    return d, e


@pytest.mark.parametrize("q", ["كم مدة الاجازة؟", "كم مدة التوقيف؟", "مين يصدر القرار؟"])
def test_generic_questions_are_clarified_not_guessed(engine, q):
    d, _ = respond(engine, q)
    assert d.kind.startswith("clarify") and len(d.options or d.systems) >= 2


@pytest.mark.parametrize("q", ["مين فاز بالدوري السعودي؟", "كم سعر الدولار؟", "وش احسن لابتوب للبرمجة؟"])
def test_off_topic_is_not_answered(engine, q):
    assert respond(engine, q)[0].kind == "not_found"


def test_dialect_verbs_meet_the_stored_wording():
    assert {"غياب", "فصل"} <= set(words("الفرد اذا غاب كم يوم يفصلونه")) and {"غياب", "فصل"} <= set(words("متى يفصل الفرد لغيابه"))
    assert "ايداع" in words("كيف اودع فلوس") and "ايداع" in words("آلية إيداع مبلغ مالي")
    assert words("الفرد اذا غااب") == words("الفرد اذا غاب")          # a letter typed twice
    assert "ومت" not in words("ومتى تنصرف")                         # a joined question word is dropped


@pytest.mark.parametrize("q,expect", [
    ("الفرد اذا غاب كم يوم يفصلونه؟", "يفصل الفرد لغيابه"),
    ("كيف اودع فلوس لسجين؟", "إيداع مبلغ"),
    ("انا فرد وغبت عشرين يوم بدون عذر يفصلوني؟", "يفصل الفرد لغيابه"),
])
def test_dialect_questions_find_their_entry(engine, q, expect):
    from fatin.intents import read
    d, e = respond(engine, read(q).question)
    assert d.kind == "answer" and expect in e.question


def test_the_kind_of_question_picks_the_entry():
    assert qtype("مكافأة نهاية الخدمة كم تكون؟") == "qty" and qtype("هل تُصرف مكافأة نهاية الخدمة؟") == "yn"
    assert qtype("العسكري متى ياخذ المكافأة") == "when" and qtype("وش هو مركز ثقة") == "what"


def test_quantity_question_is_not_answered_with_a_yes(engine):
    _, e = respond(engine, "مكافأة نهاية الخدمة كم تكون؟")
    assert not e.question.startswith("هل")


def test_a_chosen_system_does_not_hide_a_better_answer(engine):
    kb = engine.current().kb
    retire = kb.systems.index("نظام التقاعد")
    d, e = respond(engine, "الفرد اذا غاب كم يوم يفصلونه؟", ctx=retire)
    assert d.kind == "answer" and kb.systems[e.system] == "نظام الأفراد" and d.elsewhere == retire
    c = login(client(engine), engine.store)
    m = ask(c, "الفرد اذا غاب كم يوم يفصلونه؟", context_system=retire)["meta"]
    assert m["elsewhere"] == "نظام التقاعد" and m["source"]["system"] == "نظام الأفراد"


def test_a_generic_word_of_a_system_name_does_not_choose_it(engine):
    st = engine.current()
    assert st.dialog.mentioned_system("ومتى تنصرف للعسكري؟") is None
    assert st.dialog.mentioned_system("وش النظام اللي ينظم التفتيش") is None
    assert st.kb.systems[st.dialog.mentioned_system("سؤال عن لائحة الشرطة العسكرية")] == "لائحة الشرطة العسكرية"


def test_follow_ups_keep_their_topic(engine):
    _, e = respond(engine, "ومتى تنصرف للعسكري؟", prev="مكافأة نهاية الخدمة كم تكون؟")
    assert "مكافأة نهاية الخدمة" in e.question and "العسكري" in e.question
    _, e = respond(engine, "وكم أقصى مدة لها؟", prev="ما مدة الإجازة الاعتيادية التي يستحقها الضابط سنويًا؟")
    assert "الاعتيادية" in e.question


@pytest.mark.parametrize("q", ["كم مدة إجازة الأمومة؟", "كم مدة إجازة الزواج؟", "كم مدة اجازه الحج", "كم بدل الغلاء"])
def test_a_missing_subject_is_not_answered_by_another_leave(engine, q):
    # the everyday words («مدة»، «إجازة») match many entries; the word that names the subject matches none of them
    d, e = respond(engine, q)
    assert d.kind != "answer", e.question if e else None


def test_tanween_alif_is_not_part_of_the_word():
    assert words("مبلغاً") == words("مبلغ") and words("شكراً جزيلاً") == words("شكر جزيل")
