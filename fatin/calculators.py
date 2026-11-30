"""Calculators on the regulations: the earliest promotion date, the retirement age date, the pension or end-of-service
reward, and the annual leave balance.

Every rule below is taken from an article's text and cites it (system, article, the words it rests on). The cited
words are checked against the official texts in tests (kb/official/articles-review.csv), so a rule cannot drift from
its article unnoticed. The employee types the inputs; nothing is read from their records. Results are estimates
that state the article they come from; the decision stays with the employee's department.
"""
from dataclasses import dataclass, field

OFFICER, INDIVIDUAL, CIVILIAN = "officer", "individual", "civilian"
CATEGORY = {OFFICER: "ضابط", INDIVIDUAL: "فرد", CIVILIAN: "موظف مدني"}

OFFICERS = "نظام خدمة الضباط"
INDIVIDUALS = "نظام الأفراد"
RETIREMENT = "نظام التقاعد"
HR = "اللائحة التنفيذية للموارد البشرية"

# (system, article, words the rule rests on, as printed in the article)
CITES = {
    "promo_officer": (OFFICERS, 18, "ست سنوات على الأقل فى رتبة نقيب"),
    "promo_officer_reports": (OFFICERS, 19, "فتؤخر ترقيته لمدة ستة شهور"),
    "promo_individual": (INDIVIDUALS, 8, "من رقيب إلى رقيب أول أربع سنوات على الأقل"),
    "promo_individual_waiver": (INDIVIDUALS, 9, "عدا شرط المدة وتوفر الشاغر"),
    "retire_age": (RETIREMENT, 11, "يحال الضابط إلى التقاعد إذا بلغ السن"),
    "retire_keep": (RETIREMENT, 13, "على أن لا تتجاوز أربع سنوات"),
    "retire_birth": (RETIREMENT, 14, "فيحسب العمر من اليوم الأول من الشهر السابع"),
    "pension_right": (RETIREMENT, 7, "ثمانية عشر عامًا أو بلغت خدمته الفعلية العسكرية والمدنية عشرين عامًا"),
    "pension_rate": (RETIREMENT, 8, "على أن لا يتجاوز المعاش مقدار هذا الراتب"),
    "pension_reward": (RETIREMENT, 9, "وراتب ثلاثة أشهر عن كل سنة تزيد عن ذلك"),
    "pension_salary": (RETIREMENT, 10, "على أساس آخر راتب كان يتقاضاه العسكري"),
    "pension_unfit": (RETIREMENT, 15, "على أساس (70%) من الراتب الشهري الأخير"),
    "pension_excluded": (RETIREMENT, 6, "كسور الشهر في مدة الخدمة"),
    "leave_officer": (OFFICERS, 88, "إجازة اعتيادية مدتها خمسة وأربعون يوماً في السنة"),
    "leave_individual": (INDIVIDUALS, 47, "إجازة سنوية مدتها ثلاثون يوما في السنة"),
    "leave_civilian": (HR, 130, "إجازة عادية مدتها (ستة وثلاثون) يوماً"),
    "leave_civilian_expiry": (HR, 131, "خلال مدة لا تتجاوز (ثلاث) سنوات من نهاية سنة استحقاقها"),
    "leave_civilian_comp": (HR, 133, "بما لا يزيد على (اثنين وسبعين) يوماً من الرصيد"),
}

OFFICER_RANKS = ["ملازم", "ملازم أول", "نقيب", "رائد", "مقدم", "عقيد", "عميد", "لواء", "فريق"]
INDIVIDUAL_RANKS = ["جندي", "جندي أول", "عريف", "وكيل رقيب", "رقيب", "رقيب أول", "رئيس رقباء"]

# نظام خدمة الضباط، المادة 18: years at least in a rank before promotion to the next
PROMO_OFFICER = {"ملازم": 2, "ملازم أول": 4, "نقيب": 6, "رائد": 4, "مقدم": 4, "عقيد": 4, "عميد": 4, "لواء": 2}
PROMO_OFFICER_PILOT = {"ملازم أول": 3, "نقيب": 5}
# نظام الأفراد، المادة 8 (رئيس الرقباء يرقى إلى ملازم بأمر من القائد الأعلى)
PROMO_INDIVIDUAL = {"جندي": 2, "جندي أول": 2, "عريف": 3, "وكيل رقيب": 3, "رقيب": 4, "رقيب أول": 5, "رئيس رقباء": 5}
NEXT_INDIVIDUAL = {**dict(zip(INDIVIDUAL_RANKS, INDIVIDUAL_RANKS[1:])), "رئيس رقباء": "ملازم"}

# نظام التقاعد العسكري، المادة 11: (in the armed forces except pilots, pilots)
RETIRE_OFFICER = {"ملازم": (44, 42), "ملازم أول": (44, 42), "نقيب": (48, 46), "رائد": (50, 48), "مقدم": (52, 50),
                  "عقيد": (54, 52), "عميد": (56, 54), "لواء": (58, 56)}
RETIRE_INDIVIDUAL = {"جندي": 44, "جندي أول": 44, "عريف": 46, "وكيل رقيب": 48, "رقيب": 50, "رقيب أول": 50, "رئيس رقباء": 52}

LEAVE = {   # days a year, the most that can be taken in one year (None = not set by the article)
    OFFICER: (45, 90, "leave_officer"),
    INDIVIDUAL: (30, 60, "leave_individual"),
    CIVILIAN: (36, None, "leave_civilian"),
}

REASONS = {
    "age": "بلوغ سن التقاعد النظامي",
    "request": "بطلبه وموافقة الوزير",
    "public_interest": "فصل لمصلحة العمل",
    "death_disability": "الوفاة أو العجز عن العمل",
    "disciplinary": "حكم تأديبي أو فصل للغياب أو لجريمة",
    "other": "سبب آخر",
}

DISCLAIMER = "تقدير محسوب من نص المادة كما ورد في بيانات فطين، وقد توجد تعديلات أو قرارات لاحقة. القرار الرسمي لجهتك المختصة."


class CalcError(ValueError):
    """An input that does not fit; the message is shown to the employee as is."""


@dataclass
class Result:
    title: str
    answer: str                                   # the one line that answers
    details: list[str] = field(default_factory=list)
    conditions: list[str] = field(default_factory=list)
    cites: list[str] = field(default_factory=list)  # keys of CITES

    def as_dict(self) -> dict:
        return {"title": self.title, "answer": self.answer, "details": self.details, "conditions": self.conditions,
                "sources": [{"system": CITES[k][0], "article": CITES[k][1]} for k in dict.fromkeys(self.cites)],
                "disclaimer": DISCLAIMER}


# ---------------------------------------------------------------- inputs
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def _num(v, name: str, lo: float, hi: float, whole=True) -> float:
    try:
        x = float(str(v).translate(_DIGITS).replace(",", "").strip())
    except (TypeError, ValueError):
        raise CalcError(f"{name}: اكتب رقماً") from None
    if whole and x != int(x):
        raise CalcError(f"{name}: اكتب رقماً صحيحاً")
    if not lo <= x <= hi:
        raise CalcError(f"{name}: القيمة بين {lo:g} و{hi:g}")
    return int(x) if whole else x


def _hijri(v, name: str) -> tuple[int, int, int]:
    if isinstance(v, dict):
        parts = [v.get("y"), v.get("m"), v.get("d")]
    else:
        parts = str(v or "").translate(_DIGITS).replace("-", "/").split("/")
    if len(parts) != 3:
        raise CalcError(f"{name}: اكتب التاريخ الهجري بالشكل سنة/شهر/يوم، مثل 1440/03/15")
    y, m, d = (_num(p, name, 1, 9999) for p in parts)
    if not (1300 <= y <= 1500 and 1 <= m <= 12 and 1 <= d <= 30):
        raise CalcError(f"{name}: تاريخ هجري غير صحيح")
    return y, m, d


def _choice(v, name: str, options) -> str:
    if v not in options:
        raise CalcError(f"{name}: اختر من القائمة")
    return v


def _fmt(d: tuple[int, int, int]) -> str:
    return f"{d[0]}/{d[1]:02d}/{d[2]:02d}هـ"


def _add_years(d, years: float):
    whole = int(years)
    months = round((years - whole) * 12)
    y, m = d[0] + whole, d[1] + months
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return y, m, d[2]


def _years(n: float) -> str:
    n = int(n) if n == int(n) else n
    return {1: "سنة واحدة", 2: "سنتان"}.get(n, f"{n} سنوات" if isinstance(n, int) and 3 <= n <= 10 else f"{n} سنة")


def _riyal(x: float) -> str:
    return f"{x:,.2f} ريال".replace(".00 ", " ")


# ---------------------------------------------------------------- calculators
def promotion(inp: dict) -> Result:
    cat = _choice(inp.get("category"), "الصفة", (OFFICER, INDIVIDUAL))
    since = _hijri(inp.get("since"), "تاريخ الحصول على الرتبة الحالية")
    if cat == OFFICER:
        rank = _choice(inp.get("rank"), "الرتبة", OFFICER_RANKS)
        if rank == "فريق":
            return Result("موعد الترقية", "رتبة فريق أعلى رتبة تحدد لها المادة 18 مدة للترقية.", cites=["promo_officer"])
        pilot = inp.get("pilot") == "yes"
        years = PROMO_OFFICER_PILOT[rank] if pilot and rank in PROMO_OFFICER_PILOT else PROMO_OFFICER[rank]
        nxt = OFFICER_RANKS[OFFICER_RANKS.index(rank) + 1] + (" طيار" if pilot and rank in PROMO_OFFICER_PILOT else "")
        due = _add_years(since, years)
        return Result(
            "موعد الترقية",
            f"أقرب موعد تكتمل فيه مدة الترقية إلى رتبة {nxt}: {_fmt(due)}",
            details=[f"المدة النظامية في رتبة {rank}{' طيار' if pilot and rank in PROMO_OFFICER_PILOT else ''}: {_years(years)} على الأقل (المادة 18).",
                     f"تبدأ من تاريخ الحصول على الرتبة الحالية: {_fmt(since)}."],
            conditions=["اكتمال المدة لا يكفي وحده: يلزم توفر الشروط العامة للترقية في النظام.",
                        "من ملازم إلى رائد: إذا كانت تقارير الكفاءة غير مرضية تؤخر الترقية ستة أشهر، ثم ستة أخرى (المادة 19)."],
            cites=["promo_officer", "promo_officer_reports"])
    rank = _choice(inp.get("rank"), "الرتبة", INDIVIDUAL_RANKS)
    years = PROMO_INDIVIDUAL[rank]
    due = _add_years(since, years)
    nxt = NEXT_INDIVIDUAL[rank]
    cond = ["النجاح في اختبار الترقية، والمؤهل العلمي، واجتياز الدورات الحتمية، وتوصية قائد الوحدة، ووجود شاغر في التشكيلات (المادة 8).",
            "يجوز للوزير الإعفاء من الشروط عدا شرط المدة وتوفر الشاغر (المادة 9)."]
    if rank == "رئيس رقباء":
        cond.insert(0, "الترقية من رئيس رقباء إلى ملازم بأمر من القائد الأعلى للقوات المسلحة بناءً على توصية الوزير (المادة 8).")
    return Result("موعد الترقية", f"أقرب موعد تكتمل فيه مدة الترقية إلى رتبة {nxt}: {_fmt(due)}",
                  details=[f"المدة النظامية من {rank} إلى {nxt}: {_years(years)} على الأقل (المادة 8).",
                           f"تبدأ من تاريخ الحصول على الرتبة الحالية: {_fmt(since)}."],
                  conditions=cond, cites=["promo_individual", "promo_individual_waiver"])


def retirement_age(inp: dict) -> Result:
    cat = _choice(inp.get("category"), "الصفة", (OFFICER, INDIVIDUAL))
    birth = _hijri(inp.get("birth"), "تاريخ الميلاد الهجري")
    if cat == OFFICER:
        rank = _choice(inp.get("rank"), "الرتبة", OFFICER_RANKS)
        if rank == "فريق":
            return Result("سن التقاعد", "رتبة فريق فأعلى لا تحدد لها سن للإحالة إلى التقاعد، بل يحالون بأمر ملكي (المادة 11).",
                          cites=["retire_age"])
        pilot = inp.get("pilot") == "yes"
        age = RETIRE_OFFICER[rank][1 if pilot else 0]
        who = f"{rank}{' طيار' if pilot else ''}"
    else:
        rank = _choice(inp.get("rank"), "الرتبة", INDIVIDUAL_RANKS)
        age, who = RETIRE_INDIVIDUAL[rank], rank
    at = _add_years(birth, age)
    return Result("سن التقاعد", f"تبلغ سن التقاعد النظامية لرتبة {who} ({age} سنة) في {_fmt(at)}",
                  details=[f"السن في المادة 11 تتبع الرتبة: إذا رُقّيت قبل هذا التاريخ تتغير السن.",
                           "إذا كان يوم الميلاد مجهولاً يحسب العمر من أول الشهر السابع للعام الهجري الذي ولد فيه (المادة 14)."],
                  conditions=["يجوز إبقاء الضابط بعد السن سنتين إذا كان بقاؤه ضرورياً، وتمدد سنة فأخرى على ألا تتجاوز أربع سنوات (المادة 13).",
                              "الضابط الطبيب يجوز تمديد خدمته حتى عشر سنوات على فترات لا تتجاوز كل منها خمس سنوات، ويحال متى بلغ 65 سنة (المادة 13)."]
                  if cat == OFFICER else [],
                  cites=["retire_age", "retire_birth"] + (["retire_keep"] if cat == OFFICER else []))


def pension(inp: dict) -> Result:
    salary = _num(inp.get("salary"), "آخر راتب", 1, 200000, whole=False)
    years = _num(inp.get("years"), "سنوات الخدمة الفعلية", 0, 60)
    months = _num(inp.get("months") or 0, "الأشهر", 0, 11)
    age = _num(inp.get("age"), "العمر", 17, 80)
    reason = _choice(inp.get("reason"), "سبب انتهاء الخدمة", REASONS)
    service = years + months / 12
    cites = ["pension_right", "pension_salary", "pension_excluded"]
    right = None
    if reason == "death_disability":
        right = "انتهت خدمته بسبب الوفاة أو العجز عن العمل مهما كانت مدة خدمته (المادة 7، الفقرة 3)."
    elif reason == "age":
        right = "بلغ سن التقاعد النظامي مهما كانت مدة خدمته (المادة 7، الفقرة 3)."
    elif years >= 18 or age >= 55:
        right = "خدمته الفعلية 18 سنة فأكثر أو أكمل 55 سنة من العمر (المادة 7، الفقرة 1)."
    elif reason in ("request", "public_interest") and years >= 15:
        right = "خدمته الفعلية 15 سنة فأكثر وكانت إحالته بطلبه وموافقة الوزير أو فُصل لمصلحة العمل (المادة 7، الفقرة 2)."
    details = [f"مدة الخدمة المحسوبة: {years} سنة و{months} شهر؛ كسور الشهر لا تحسب (المادة 6).",
               f"الحساب على آخر راتب: {_riyal(salary)} (المادة 10)."]
    if right:
        monthly = min(salary * service / 35, salary)            # article 8: not more than the last basic salary
        cites.append("pension_rate")
        details.insert(0, f"يستحق معاشاً لأنه {right}")
        details.append(f"المعاش = آخر راتب أساسي × مدة الخدمة ÷ 35، ولا يتجاوز آخر راتب أساسي (المادة 8) = {_riyal(salary)} × {service:.2f} ÷ 35.")
        answer = f"المعاش الشهري التقريبي: {_riyal(monthly)}"
        if reason == "death_disability":
            alt = salary * 0.70
            cites.append("pension_unfit")
            details.append(f"في الوفاة أو عدم اللياقة الطبية بغير سبب العمل: 70٪ من آخر راتب ({_riyal(alt)}) "
                           "أو المحسوب بالمادة 8، أيهما أكثر (المادة 15).")
            if alt > monthly:
                answer = f"المعاش الشهري التقريبي: {_riyal(alt)} (70٪ من آخر راتب، لأنه أكثر)"
        conditions = ["الإصابة بسبب العمل لها أحكام أخرى في المواد 17 و18 لم تُحسب هنا."]
        return Result("المعاش التقاعدي", answer, details, conditions, cites)
    # no pension: the end-of-service reward, article 9
    cites.append("pension_reward")
    first = min(service, 5)
    if reason == "disciplinary":
        rest = max(service - 5, 0)
        months_pay = first * 1 + rest * 2
        rule = "راتب شهر عن كل سنة من الخمس الأولى، وراتب شهرين عن كل سنة بعدها (المادة 9، الفقرة ب)."
    else:
        second = min(max(service - 5, 0), 5)
        rest = max(service - 10, 0)
        months_pay = first * 1 + second * 2 + rest * 3
        rule = "راتب شهر عن كل سنة من الخمس الأولى، وشهرين عن كل سنة من الخمس التالية، وثلاثة أشهر عن كل سنة بعدها (المادة 9، الفقرة أ)."
    details = ["لا يستحق معاشاً: لم تتوفر حالة من حالات المادة 7، فيستحق مكافأة."] + details + [rule,
               f"المجموع: رواتب {months_pay:.2f} شهر × {_riyal(salary)}."]
    conditions = ["كسور السنة حُسبت بنسبتها من السنة.",
                  "في الحكم التأديبي قد يقضي الحكم بالحرمان من المكافأة (المادة 9، الفقرة ب).",
                  "الخدمة المدنية لم تُحسب هنا: يستحق المعاش أيضاً إذا بلغت خدمته العسكرية والمدنية 20 سنة، أو 15 سنة "
                  "وكانت إحالته بطلبه أو فُصل لمصلحة العمل، بشرط ألا تقل العسكرية عن 8 سنوات (المادة 7، الفقرة أ). "
                  "وإلا فتُسوّى مكافأة عن كل خدمة بنظامها (المادة 7، الفقرة ب)."]
    return Result("مكافأة نهاية الخدمة", f"المكافأة التقريبية: {_riyal(months_pay * salary)} (مرة واحدة)", details, conditions, cites)


def leave_balance(inp: dict) -> Result:
    cat = _choice(inp.get("category"), "الصفة", LEAVE)
    years = _num(inp.get("years"), "سنوات الاستحقاق", 0, 45)
    used = _num(inp.get("used") or 0, "الأيام التي تمتعت بها", 0, 5000)
    rate, cap, cite = LEAVE[cat]
    earned = rate * years
    balance = max(earned - used, 0)
    details = [f"الاستحقاق: {rate} يوماً عن كل سنة × {years} = {earned} يوماً، ناقص {used} يوماً تمتعت بها."]
    conditions = []
    cites = [cite]
    if cat == OFFICER:
        details.append("يجوز ضم الإجازات المستحقة لأكثر من سنة، على ألا يزيد ما يتمتع به الضابط في السنة عن 90 يوماً (المادة 88).")
        conditions.append(f"أقصى ما يمكن التمتع به هذه السنة: {min(balance, cap)} يوماً.")
    elif cat == INDIVIDUAL:
        details.append("يجوز ضم الإجازات، على ألا يزيد ما يتمتع به الفرد في السنة الهجرية عن 60 يوماً، ولا تقل الفترة عن 15 يوماً، "
                       "ولا تزيد على مرتين في السنة (المادة 47).")
        conditions.append(f"أقصى ما يمكن التمتع به هذه السنة الهجرية: {min(balance, cap)} يوماً.")
    else:
        cites += ["leave_civilian_expiry", "leave_civilian_comp"]
        details.append("يجب التمتع بالإجازة خلال ثلاث سنوات من نهاية سنة استحقاقها، ويجوز تأجيلها لسنة رابعة بموافقة الجهة، "
                       "وإلا سقط الحق فيها (المادة 131).")
        comp = min(balance, 72)
        conditions.append(f"عند انتهاء الخدمة لغير الوفاة أو العجز الصحي: يعوض بما لا يزيد على 72 يوماً من الرصيد ({comp} يوماً هنا) (المادة 133).")
        if inp.get("salary"):
            salary = _num(inp.get("salary"), "الراتب الأساسي", 1, 200000, whole=False)
            conditions.append(f"قيمة التعويض التقريبية: {_riyal(salary / 30 * comp)} على أساس آخر راتب أساسي ÷ 30 يوماً.")
        if years > 3:
            conditions.append("رصيد السنوات الأقدم من ثلاث (أو أربع بموافقة) قد يكون سقط؛ راجع جهتك.")
    return Result("رصيد الإجازة", f"رصيد إجازتك {'العادية' if cat == CIVILIAN else 'الاعتيادية' if cat == OFFICER else 'السنوية'} التقريبي: {balance} يوماً",
                  details, conditions, cites)


def service_duration(inp: dict) -> Result:
    start = _hijri(inp.get("start"), "تاريخ بداية الخدمة الهجري")
    end = _hijri(inp.get("end"), "تاريخ نهاية الخدمة الهجري")
    months = (end[0] * 12 + end[1]) - (start[0] * 12 + start[1])
    if end[2] < start[2]:
        months -= 1                                   # كسور الشهر لا تحسب (المادة 6)
    if months < 0:
        raise CalcError("تاريخ النهاية قبل تاريخ البداية")
    years, rem = months // 12, months % 12
    return Result(
        "مدة الخدمة",
        f"مدة الخدمة المحسوبة: {years} سنة و{rem} شهر ({_fmt(start)} ← {_fmt(end)})",
        details=[f"من {_fmt(start)} إلى {_fmt(end)}.",
                 "تُحسب الشهور الكاملة فقط؛ كسور الشهر لا تُحسب (المادة 6)."],
        conditions=["المادة 6 تستثني من مدة الخدمة مدداً معينة (مثل الإجازات بدون راتب ومدد الإيقاف)؛ اطرحها إن وُجدت.",
                    "هذه المدة تُستخدم مدخلاً في حاسبتي المعاش والترقية، والمدة الرسمية لدى جهتك."],
        cites=["pension_excluded"])


# ---------------------------------------------------------------- catalogue for the page
_CAT_MIL = [{"value": OFFICER, "label": "ضابط"}, {"value": INDIVIDUAL, "label": "فرد"}]
_CAT_ALL = _CAT_MIL + [{"value": CIVILIAN, "label": "موظف مدني"}]
_RANKS = {OFFICER: OFFICER_RANKS, INDIVIDUAL: INDIVIDUAL_RANKS}
_PILOT = {"name": "pilot", "label": "طيار؟", "type": "choice", "options": [{"value": "no", "label": "لا"}, {"value": "yes", "label": "نعم"}],
          "show_if": {"category": [OFFICER]}}

CALCULATORS = {
    "promotion": {"title": "موعد الترقية", "icon": "rise", "blurb": "متى تكتمل مدة رتبتك الحالية",
                  "fields": [{"name": "category", "label": "الصفة", "type": "choice", "options": _CAT_MIL},
                             {"name": "rank", "label": "رتبتك الحالية", "type": "rank"}, _PILOT,
                             {"name": "since", "label": "تاريخ الحصول عليها (هجري)", "type": "hijri"}],
                  "run": promotion},
    "retirement_age": {"title": "سن التقاعد", "icon": "clock", "blurb": "متى تبلغ السن النظامية لرتبتك",
                       "fields": [{"name": "category", "label": "الصفة", "type": "choice", "options": _CAT_MIL},
                                  {"name": "rank", "label": "رتبتك الحالية", "type": "rank"}, _PILOT,
                                  {"name": "birth", "label": "تاريخ الميلاد (هجري)", "type": "hijri"}],
                       "run": retirement_age},
    "pension": {"title": "المعاش أو المكافأة", "icon": "wallet", "blurb": "تقدير المعاش العسكري أو مكافأة نهاية الخدمة",
                "fields": [{"name": "salary", "label": "آخر راتب أساسي (ريال)", "type": "number"},
                           {"name": "years", "label": "سنوات الخدمة الفعلية", "type": "number"},
                           {"name": "months", "label": "وأشهر", "type": "number", "optional": True},
                           {"name": "age", "label": "العمر عند انتهاء الخدمة", "type": "number"},
                           {"name": "reason", "label": "سبب انتهاء الخدمة", "type": "select",
                            "options": [{"value": k, "label": v} for k, v in REASONS.items()]}],
                "run": pension},
    "leave": {"title": "رصيد الإجازة", "icon": "calendar", "blurb": "كم بقي لك من الإجازة السنوية",
              "fields": [{"name": "category", "label": "الصفة", "type": "choice", "options": _CAT_ALL},
                         {"name": "years", "label": "عدد السنوات التي استحققت عنها الإجازة", "type": "number"},
                         {"name": "used", "label": "الأيام التي تمتعت بها خلالها", "type": "number"},
                         {"name": "salary", "label": "الراتب الأساسي (اختياري، لتقدير التعويض)", "type": "number", "optional": True,
                          "show_if": {"category": [CIVILIAN]}}],
              "run": leave_balance},
    "service": {"title": "مدة الخدمة", "icon": "calendar", "blurb": "احسب مدة خدمتك المحسوبة بين تاريخين",
                "fields": [{"name": "start", "label": "تاريخ بداية الخدمة (هجري)", "type": "hijri"},
                           {"name": "end", "label": "تاريخ نهاية الخدمة (هجري)", "type": "hijri"}],
                "run": service_duration},
}


# What each calculator rests on, by CITES key.
USES = {
    "promotion": ["promo_officer", "promo_officer_reports", "promo_individual", "promo_individual_waiver"],
    "retirement_age": ["retire_age", "retire_keep", "retire_birth"],
    "pension": ["pension_right", "pension_rate", "pension_reward", "pension_salary", "pension_unfit", "pension_excluded"],
    "leave": ["leave_officer", "leave_individual", "leave_civilian", "leave_civilian_expiry", "leave_civilian_comp"],
    "service": ["pension_excluded"],
}

# Articles the Bureau of Experts' site marks as amended (orange in its print). The print carries the text BEFORE the
# amendment, so a rule taken from it may be out of date. Found from the received prints (29/10/2026); an article
# leaves this list only when its latest text is in the official table and the rule is re-checked against it.
AMENDED = {
    INDIVIDUALS: {4, 5, 6, 13, 14, 16, 17, 22, 23, 26, 28, 46, 47, 53, 56, 58, 61},
    # «نظام التقاعد» 35 مادة: النص بتعديلاته من الملف المعتمد المستلم (02/11/2026)
    # «نظام السجن والتوقيف» 4، 20، 25: نص آخر تعديل في الجدول من نسخة النظام المستلمة (01/11/2026)
    # «نظام خدمة الضباط» 60 مادة: نص آخر تعديل من كتاب آل جمّاح المعتمد مصدراً (02/11/2026)
}

# What each category's path through a calculator rests on: a path opens on its own when all its articles are ready,
# so the officer's leave does not wait for the individual's article 47.
PATHS = {
    "promotion": {OFFICER: ["promo_officer", "promo_officer_reports"], INDIVIDUAL: ["promo_individual", "promo_individual_waiver"]},
    "retirement_age": {OFFICER: ["retire_age", "retire_keep", "retire_birth"], INDIVIDUAL: ["retire_age", "retire_birth"]},
    "pension": {None: USES["pension"]},
    "leave": {OFFICER: ["leave_officer"], INDIVIDUAL: ["leave_individual"],
              CIVILIAN: ["leave_civilian", "leave_civilian_expiry", "leave_civilian_comp"]},
    "service": {None: ["pension_excluded"]},
}


def _under_review() -> set[tuple[str, int]]:
    """Articles the official table does not mark approved yet (words a reading did not confirm, or amended)."""
    import csv
    from pathlib import Path
    path = Path(__file__).resolve().parent.parent / "kb" / "official" / "articles-review.csv"
    if not path.exists():
        return set()
    with path.open(encoding="utf-8-sig") as f:
        return {(r["النظام"], int(r["رقم المادة"])) for r in csv.DictReader(f) if r.get("حالة الاعتماد", "").strip() != "معتمد"}


REVIEW = _under_review()


def _blocked(cites) -> list[tuple[str, int]]:
    out = []
    for c in cites:
        system, article, _ = CITES[c]
        if article in AMENDED.get(system, ()) or (system, article) in REVIEW:
            out.append((system, article))
    return out


def stale(key: str) -> list[tuple[str, int]]:
    """The articles this calculator rests on whose text may be out of date (amended, or not yet approved)."""
    return _blocked(USES[key])


def open_paths(key: str) -> list:
    """The categories this calculator can serve now (None: one path for everyone)."""
    return [cat for cat, cites in PATHS.get(key, {}).items() if not _blocked(cites)]


def available(key: str) -> bool:
    return key in CALCULATORS and bool(open_paths(key))


def catalogue() -> list[dict]:
    """The calculators an employee may use, each with only the categories whose articles are all ready."""
    out = []
    for k, c in CALCULATORS.items():
        paths = open_paths(k)
        if not paths:
            continue
        fields = []
        for f in c["fields"]:
            if f["name"] == "category" and None not in paths:
                f = {**f, "options": [o for o in f["options"] if o["value"] in paths]}
            fields.append(f)
        out.append({"key": k, **{x: v for x, v in c.items() if x not in ("run", "fields")}, "fields": fields, "ranks": _RANKS})
    return out


def run(key: str, inputs: dict) -> dict:
    if key not in CALCULATORS:
        raise CalcError("حاسبة غير معروفة")
    if not isinstance(inputs, dict):
        raise CalcError("مدخلات غير صالحة")
    return CALCULATORS[key]["run"](inputs).as_dict()


def check_path(key: str, inputs: dict):
    """Refuse a category whose path is still closed (the rules themselves are tested on every path)."""
    paths = open_paths(key)
    cat = inputs.get("category") if isinstance(inputs, dict) else None
    if None not in paths and cat in CATEGORY and cat not in paths:
        raise CalcError(f"هذه الحاسبة متوقفة لصفة «{CATEGORY[cat]}» حتى يُعتمد نص آخر تعديل للمادة التي تعتمد عليها.")
