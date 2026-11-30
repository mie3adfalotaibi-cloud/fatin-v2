"""Short follow-ups that swap one detail of the previous question: «كم إجازة الضابط العرضية؟» then
«وللفرد؟» means «كم إجازة الفرد العرضية؟». The follow-up's word replaces the previous question's word of
the same kind (a rank or category, a leave type, inside or outside the Kingdom); a word of no known kind
is not guessed at and the older follow-up path decides."""
from __future__ import annotations

from .textnorm import norm

# each kind: normalised form → the word written into the rewritten question
KINDS = [
    {w: w for w in ("الضابط", "الفرد", "الجندي", "العريف", "الوكيل", "الرقيب", "الملازم", "النقيب", "الرايد",
                    "المقدم", "العقيد", "العميد", "اللواء", "الموظف", "المدني", "المتقاعد")}
    | {"الضباط": "الضابط", "الافراد": "الفرد", "ضابط": "الضابط", "فرد": "الفرد", "عقيد": "العقيد", "رقيب": "الرقيب",
       "جندي": "الجندي", "عريف": "العريف", "نقيب": "النقيب", "رايد": "الرايد", "مقدم": "المقدم", "عميد": "العميد",
       "لواء": "اللواء", "ملازم": "الملازم", "موظف": "الموظف", "مدني": "المدني", "وكيل": "الوكيل", "متقاعد": "المتقاعد"},
    {"العاديه": "العاديه", "الاعتياديه": "الاعتياديه", "السنويه": "السنويه", "العرضيه": "العرضيه",
     "الاضطراريه": "الاضطراريه", "المرضيه": "المرضيه", "الاستثناييه": "الاستثناييه", "الدراسيه": "الدراسيه",
     "الامومه": "الامومه", "الوضع": "الوضع", "مرضيه": "المرضيه", "عرضيه": "العرضيه", "سنويه": "السنويه",
     "اضطراريه": "الاضطراريه", "استثناييه": "الاستثناييه", "دراسيه": "الدراسيه"},
    {"داخل": "داخل", "خارج": "خارج", "برا": "خارج", "بره": "خارج"},
]
KINDS = [{norm(k): norm(v) for k, v in t.items()} for t in KINDS]   # the same spelling the questions get
FILLER = {"طيب", "و", "طب", "اوكي", "وش", "عن", "بالنسبه", "وبالنسبه", "حق", "وحق", "ماذا", "وماذا", "ايش", "وايش",
          "المملكه", "كم", "وكم", "اذا", "واذا", "كان", "لو", "ولو"}
FILLER = {norm(w) for w in FILLER}
PREFIXES = ("ولل", "وال", "وب", "ول", "و", "لل", "ال", "ل", "ب")


def _kind(word: str):
    """(kind index, written form) for a word, trying it bare and without a leading و/ل/ب/ال."""
    forms = [word] + [word[len(p):] for p in PREFIXES if word.startswith(p) and len(word) - len(p) >= 2]
    for f in forms:
        for k, table in enumerate(KINDS):
            for cand in (f, "ال" + f):
                if cand in table:
                    return k, table[cand]
    return None


def rewrite(previous: str, q: str) -> str | None:
    """The previous question with the follow-up's details swapped in, or None when it is not such a follow-up."""
    words = norm(q).split()
    if not words or len(words) > 4:
        return None
    swaps = []
    for w in words:
        if w in FILLER:
            continue
        kd = _kind(w)
        if kd is None:
            return None                   # a word this cannot place: not a simple swap
        swaps.append(kd)
    if not swaps:
        return None
    prev = norm(previous).split()
    changed = False
    for k, new in swaps:
        for n, w in enumerate(prev):
            kd = _kind(w)
            if kd and kd[0] == k:
                if kd[1] != new:
                    prev[n] = new
                    changed = True
                break
        else:
            return None                   # the previous question has no word of this kind to swap
    return " ".join(prev) if changed else None
