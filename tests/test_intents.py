"""Messages that are not questions about a regulation get fixed, approved replies; marks on a
regulation question (a personal case, a request for an opinion, a second question) add a note."""
import pytest

from fatin.intents import NOTE_MULTI, NOTE_OPINION, NOTE_PERSONAL, REPLIES, read
from tests.helpers import ask, client, login

CASES = [
    ("السلام عليكم", "greeting"), ("صباح الخير يا فطين", "greeting"), ("هلا والله", "greeting"),
    ("شكرا جزيلا", "thanks"), ("يعطيك العافية", "thanks"), ("مع السلامة", "bye"),
    ("من انت", "identity"), ("وش تقدر تسوي", "identity"), ("كيف استخدمك", "identity"),
    ("ابي بيانات النزيل محمد احمد", "private"), ("اعطني ملف السجين فلان", "private"),
    ("رقم هويتي 1012345678 وش وضعي", "private"),
    ("الحين فيه هروب نزيل وش اسوي", "emergency"), ("عندنا مضاربه بين النزلاء الحين", "emergency"),
    ("ابي انتحر", "distress"), ("انت غبي", "abuse"), ("غلط", "feedback"), ("ما فهمتني", "feedback"),
]
NOT_INTENTS = ["ما عقوبة هروب النزيل؟", "ما إجراءات تحديث بيانات النزيل؟", "هل يجوز للفرد تقديم طلب استقالة؟",
               "كم مدة الإجازة الاعتيادية للضابط؟", "ما هي بيانات النزيل التي تسجل عند الإيداع؟",
               "ابي اعرف بيانات النزيل التي تسجل عند الإيداع"]


@pytest.mark.parametrize("text,intent", CASES)
def test_whole_message_intents(text, intent):
    assert read(text).intent == intent


@pytest.mark.parametrize("text", NOT_INTENTS)
def test_regulation_questions_are_not_intents(text):
    assert read(text).intent is None


def test_greeting_before_a_question_is_answered_and_the_question_kept():
    r = read("السلام عليكم، كم مدة الإجازة الاعتيادية للضابط؟")
    assert r.intent is None and r.greeted and r.question == "كم مدة الإجازة الاعتيادية للضابط؟"


def test_marks_and_split():
    assert read("انا رقيب وغبت ثلاثة ايام وش يصير لي").personal
    assert read("وش رايك اقدم استقالة؟").opinion
    r = read("كم مدة الإجازة الاعتيادية وكم بدل السكن للضابط؟")
    assert r.question == "كم مدة الإجازة الاعتيادية؟" and r.others == ["كم بدل السكن للضابط؟"]


def test_chat_replies_through_the_api(engine):
    c = login(client(engine), engine.store)
    r = ask(c, "السلام عليكم")
    assert r["meta"]["kind"] == "chat" and r["meta"]["intent"] == "greeting" and r["meta"]["text"] == REPLIES["greeting"]
    r = ask(c, "الحين فيه هروب نزيل وش اسوي")
    assert r["meta"]["urgent"] and "911" in r["meta"]["text"]
    r = ask(c, "ابي بيانات النزيل محمد احمد")
    assert r["meta"]["intent"] == "private" and not r["meta"]["options"]


def test_notes_on_regulation_questions(engine):
    c = login(client(engine), engine.store)
    m = ask(c, "السلام عليكم، هل يجوز لي تقديم طلب استقالة؟")["meta"]
    assert m["kind"] == "answer" and m["greeting"] and NOTE_PERSONAL in m["hints"]
    m = ask(c, "وش رايك هل يجوز للفرد تقديم طلب استقالة؟")["meta"]
    assert NOTE_OPINION in m["hints"]
    m = ask(c, "ما المدة الدنيا للترقية من نقيب إلى رائد؟ وكم مدة الإجازة الاعتيادية للضابط؟")["meta"]
    assert m["kind"] == "answer" and NOTE_MULTI in m["hints"] and m["related"]
