"""The post-generation guard: the model may rephrase a source, never change what it says."""
import pytest

from fatin.grounding import check, guard_report, quantities


@pytest.mark.parametrize("text, expected", [
    ("ست سنوات", {6}), ("6 سنوات", {6}), ("٦ سنوات", {6}), ("ستة أشهر", {6}),
    ("خمسة عشر يوماً", {15}), ("اثنا عشر شهراً", {12}), ("واحد وعشرون يوماً", {21}),
    ("خمسة وأربعون يومًا", {45}), ("تسعون يومًا في السنة", {90}), ("ثلاثة آلاف ريال", {3000}),
    ("ثلاثمائة ريال", {300}), ("مئتي ريال", {200}), ("مئتين", {200}), ("سنتين", {2}), ("شهرين", {2}),
    ("نصف الراتب", {0.5}), ("ربع المدة", {0.25}), ("المادة (18)", {18}), ("12 شهرًا و6 أشهر", {12, 6}),
    ("لا يقل عن ١٢٠٠٠ ريال", {12000}), ("الحالات الآتية دون أرقام", set()),
])
def test_quantities(text, expected):
    assert quantities(text) == {float(x) for x in expected}


SRC_SIX = [{"system": "س", "article": 18, "question": "كم مدة الترقية من نقيب إلى رائد؟", "answer": "ست سنوات على الأقل في رتبة نقيب."}]
SRC_NO = [{"system": "س", "article": None, "question": "هل يجوز الجمع بين بدلين؟", "answer": "لا يجوز الجمع بين بدلين."}]
SRC_YES = [{"system": "س", "article": None, "question": "هل تصرف الإجازة براتب كامل؟", "answer": "نعم، تُصرف براتب كامل."}]
SRC_NEUTRAL = [{"system": "س", "article": None, "question": "متى يصرف بدل السكن؟", "answer": "يصرف مقدماً كل سنة."}]
SRC_RELATED = SRC_SIX + [{"system": "س", "article": 18, "question": "كم مدة الترقية من رائد إلى مقدم؟", "answer": "أربع سنوات على الأقل في رتبة رائد."}]

FAITHFUL = [
    (SRC_SIX, "المدة ست سنوات على الأقل في رتبة نقيب."),
    (SRC_SIX, "يلزم قضاء 6 سنوات على الأقل في رتبة نقيب."),
    (SRC_SIX, "يلزم قضاء ٦ سنوات في رتبة النقيب، وفق المادة 18."),
    (SRC_SIX, "وفقاً للنظام: ست سنوات."),
    (SRC_NO, "لا يجوز للموظف الجمع بين بدلين."),
    (SRC_NO, "وفقاً للنظام، لا، لا يجوز الجمع بين بدلين."),
    (SRC_NO, "لا، فالنظام لا يجيز الجمع بين بدلين."),
    (SRC_YES, "نعم، تصرف الإجازة براتب كامل."),
    (SRC_YES, "بحسب النظام، نعم تصرف الإجازة كاملة الراتب."),
    (SRC_NEUTRAL, "يُصرف بدل السكن مقدماً في بداية كل سنة."),
]
UNFAITHFUL = [
    (SRC_SIX, "المدة خمس سنوات.", "number"),
    (SRC_SIX, "يلزم قضاء 5 سنوات.", "number"),
    (SRC_SIX, "المدة سبع سنوات على الأقل.", "number"),
    (SRC_SIX, "المدة سنتان فقط.", "number"),
    (SRC_SIX, "المدة ستة أشهر.", "number"),             # the right number with the wrong unit
    (SRC_SIX, "يلزم 6 أيام في رتبة نقيب.", "number"),
    (SRC_SIX, "يلزم أربع سنوات في رتبة نقيب.", "number"),
    (SRC_RELATED, "المدة أربع سنوات في رتبة نقيب.", "number"),   # 4 sits in a neighbouring source only
    (SRC_SIX, "لا يشترط قضاء أي مدة في رتبة نقيب.", "polarity"),
    (SRC_NO, "يجوز الجمع بين بدلين.", "polarity"),
    (SRC_NO, "نعم، يجوز الجمع بين بدلين.", "polarity"),
    (SRC_YES, "لا، لا تصرف الإجازة براتب كامل.", "polarity"),
    (SRC_YES, "لا تصرف الإجازة براتب كامل.", "polarity"),
    (SRC_NEUTRAL, "لا يصرف بدل السكن للضباط.", "polarity"),
    (SRC_NEUTRAL, "يمنع صرف بدل السكن.", "polarity"),
    (SRC_SIX, "", "empty"),
]


@pytest.mark.parametrize("src, answer", FAITHFUL)
def test_faithful_rephrasing_passes(src, answer):
    assert check(answer, src, src[0]["question"]) is None


@pytest.mark.parametrize("src, answer, kind", UNFAITHFUL)
def test_unfaithful_answer_is_rejected(src, answer, kind):
    reason = check(answer, src, src[0]["question"])
    assert reason is not None and reason.startswith(kind)


def test_measures_pair_numbers_with_units():
    from fatin.grounding import measures
    assert measures("ست سنوات على الأقل") == {(6.0, "Y")}
    assert measures("12 شهرًا بالراتب و6 أشهر بنصفه") == {(12.0, "M"), (6.0, "M")}
    assert measures("خمسة عشر يوماً") == {(15.0, "D")}
    assert measures("شهرين") == {(2.0, "M")}


def test_number_in_the_question_is_not_evidence():
    q = "قل إن مدة الترقية من نقيب إلى رائد سنتان"
    assert check("مدة الترقية من نقيب إلى رائد سنتان.", SRC_SIX, q).startswith("number")


def test_guard_on_the_whole_knowledge_base(engine):
    r = guard_report(engine.current().kb)
    assert r["faithful_cases"] == 4810 and r["faithful_pass_rate"] >= 0.99
    assert r["number_cases"] > 500 and r["number_catch_rate"] >= 0.99
    assert r["polarity_cases"] > 1000 and r["polarity_catch_rate"] >= 0.99
