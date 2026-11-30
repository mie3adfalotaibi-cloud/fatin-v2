"""Calculators: every rule rests on words that are really in its article, and the arithmetic follows the article."""
import csv
from pathlib import Path

import pytest

from fatin import calculators as calc
from fatin.textnorm import norm

OFFICIAL = Path(__file__).resolve().parent.parent / "kb" / "official" / "articles-review.csv"


def _articles():
    with OFFICIAL.open(encoding="utf-8-sig") as f:
        return {(r["النظام"], int(r["رقم المادة"])): r["نص المادة"] for r in csv.DictReader(f)}


@pytest.mark.parametrize("key", sorted(calc.CITES))
def test_every_rule_quotes_its_article(key):
    system, article, words = calc.CITES[key]
    text = _articles()[(system, article)]
    assert " ".join(norm(words).split()) in " ".join(norm(text).split()), f"{system} {article}"


def test_rule_tables_match_the_article_numbers():
    a = _articles()
    off18 = " ".join(norm(a[(calc.OFFICERS, 18)]).split())
    for words in ("سنتان على الأقل في رتبة ملازم", "أربع سنوات على الأقل فى رتبة ملازم أول", "ست سنوات على الأقل فى رتبة نقيب",
                  "ثلاث سنوات على الأقل فى رتبة ملازم أول طيار", "خمس سنوات على الأقل في رتبة نقيب طيار",
                  "سنتان على الأقل فى رتبة لواء"):
        assert " ".join(norm(words).split()) in off18, words
    ret11 = norm(a[(calc.RETIREMENT, 11)])
    for rank, (ground, pilot) in calc.RETIRE_OFFICER.items():
        label = "ملازم وملازم أول" if rank in ("ملازم", "ملازم أول") else rank
        assert norm(f"{label}: {ground} سنة، والطيارون {pilot} سنة") in ret11
    assert norm("رئيس رقباء: 52 سنة") in ret11 and norm("عريف: 46 سنة") in ret11


def test_promotion_officer_and_pilot():
    r = calc.run("promotion", {"category": "officer", "rank": "نقيب", "since": "1442/05/10"})
    assert "1448/05/10" in r["answer"] and "رائد" in r["answer"]
    r = calc.run("promotion", {"category": "officer", "rank": "نقيب", "pilot": "yes", "since": "1442/05/10"})
    assert "1447/05/10" in r["answer"] and "رائد طيار" in r["answer"]
    assert {"system": calc.OFFICERS, "article": 18} in r["sources"]


def test_promotion_individual_to_lieutenant_needs_a_royal_order():
    r = calc.run("promotion", {"category": "individual", "rank": "رئيس رقباء", "since": "١٤٤٠/٠٧/٠١"})   # Arabic digits
    assert "1445/07/01" in r["answer"] and "ملازم" in r["answer"] and "القائد الأعلى" in r["conditions"][0]


def test_retirement_age_by_rank():
    r = calc.run("retirement_age", {"category": "officer", "rank": "عقيد", "birth": "1400/02/20"})
    assert "1454/02/20" in r["answer"] and "54" in r["answer"]
    r = calc.run("retirement_age", {"category": "officer", "rank": "عقيد", "pilot": "yes", "birth": "1400/02/20"})
    assert "1452/02/20" in r["answer"]
    r = calc.run("retirement_age", {"category": "individual", "rank": "رقيب", "birth": "1410/01/01"})
    assert "1460/01/01" in r["answer"]
    assert "أمر ملكي" in calc.run("retirement_age", {"category": "officer", "rank": "فريق", "birth": "1400/01/01"})["answer"]


def test_pension_after_twenty_years():
    r = calc.run("pension", {"salary": 14000, "years": 20, "months": 6, "age": 45, "reason": "request"})
    assert r["title"] == "المعاش التقاعدي" and "8,200" in r["answer"]            # 14000 × 20.5 ÷ 35


def test_reward_when_no_pension():
    r = calc.run("pension", {"salary": 8000, "years": 12, "age": 35, "reason": "request"})
    assert r["title"] == "مكافأة نهاية الخدمة" and "168,000" in r["answer"]      # (5×1 + 5×2 + 2×3) × 8000
    r = calc.run("pension", {"salary": 8000, "years": 12, "age": 35, "reason": "disciplinary"})
    assert "152,000" in r["answer"]                                               # (5×1 + 7×2) × 8000


def test_pension_on_death_takes_the_larger_of_the_two():
    r = calc.run("pension", {"salary": 10000, "years": 6, "age": 30, "reason": "death_disability"})
    assert "7,000" in r["answer"]                                                 # 70% beats 10000 × 6 ÷ 35


def test_pension_is_not_more_than_the_last_salary():
    r = calc.run("pension", {"salary": 10000, "years": 40, "age": 58, "reason": "age"})
    assert "10,000" in r["answer"]                                                # 10000 × 40 ÷ 35 capped (article 8)


def test_fifteen_years_on_request_gives_a_pension():
    assert calc.run("pension", {"salary": 7000, "years": 15, "age": 40, "reason": "request"})["title"] == "المعاش التقاعدي"
    assert calc.run("pension", {"salary": 7000, "years": 15, "age": 40, "reason": "other"})["title"] == "مكافأة نهاية الخدمة"


def test_leave_balance_limits_by_category():
    r = calc.run("leave", {"category": "officer", "years": 3, "used": 60})
    assert "75 يوماً" in r["answer"] and "75 يوماً" in r["conditions"][0]
    r = calc.run("leave", {"category": "individual", "years": 4, "used": 20})
    assert "100 يوماً" in r["answer"] and "60 يوماً" in r["conditions"][0]
    r = calc.run("leave", {"category": "civilian", "years": 4, "used": 10, "salary": 9000})
    assert "134 يوماً" in r["answer"] and any("72 يوماً" in c for c in r["conditions"]) and any("21,600" in c for c in r["conditions"])


def test_service_duration_counts_whole_months_only():
    r = calc.run("service", {"start": "1440/03/15", "end": "1446/09/15"})
    assert r["title"] == "مدة الخدمة" and "6 سنة و6 شهر" in r["answer"]
    # كسور الشهر لا تحسب: اليوم الأخير قبل يوم البداية يسقط الشهر غير المكتمل (المادة 6)
    r = calc.run("service", {"start": "1440/03/15", "end": "1446/09/10"})
    assert "6 سنة و5 شهر" in r["answer"]
    assert {"system": calc.RETIREMENT, "article": 6} in r["sources"]


def test_service_duration_rejects_end_before_start():
    with pytest.raises(calc.CalcError):
        calc.run("service", {"start": "1446/01/01", "end": "1440/01/01"})


@pytest.mark.parametrize("key,inputs", [
    ("promotion", {"category": "officer", "rank": "نقيب", "since": "1442/13/01"}),
    ("promotion", {"category": "civilian", "rank": "نقيب", "since": "1442/01/01"}),
    ("pension", {"salary": "abc", "years": 5, "age": 30, "reason": "age"}),
    ("leave", {"category": "officer", "years": -1}),
    ("nothing", {}),
])
def test_bad_inputs_are_explained(key, inputs):
    with pytest.raises(calc.CalcError):
        calc.run(key, inputs)
