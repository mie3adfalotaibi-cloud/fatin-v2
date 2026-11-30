"""Post-generation guard: the model may rephrase a source, never change what it says.

Two checks, both cheap and deterministic:
  quantities  every number the answer states — in digits (6, ٦) or in words (ست، ستة، خمسة عشر،
              واحد وعشرون، ثلاثة آلاف، سنتان، نصف) — must appear in the main source (article
              numbers of any source are allowed); a number in the question proves nothing
  polarity    the answer may not flip the source: no «لا» for a «نعم», no «يجوز» for a «لا يجوز»,
              no prohibition the sources never state
A rejected answer is replaced by the source text, so a false rejection costs phrasing, not accuracy.
"""
import re

from .textnorm import norm

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_NUM = re.compile(r"\d+(?:[.,]\d+)?")

UNITS = {
    "واحد": 1, "واحده": 1, "اثنان": 2, "اثنين": 2, "اثنتان": 2, "اثنتين": 2, "اثنا": 2, "اثني": 2,
    "اثنتا": 2, "اثنتي": 2, "ثلاث": 3, "ثلاثه": 3, "اربع": 4, "اربعه": 4, "خمس": 5, "خمسه": 5,
    "ست": 6, "سته": 6, "سبع": 7, "سبعه": 7, "ثمان": 8, "ثماني": 8, "ثمانيه": 8, "تسع": 9, "تسعه": 9,
}
TEN = {"عشر": 10, "عشره": 10}
TENS = {"عشرون": 20, "عشرين": 20, "ثلاثون": 30, "ثلاثين": 30, "اربعون": 40, "اربعين": 40, "خمسون": 50,
        "خمسين": 50, "ستون": 60, "ستين": 60, "سبعون": 70, "سبعين": 70, "ثمانون": 80, "ثمانين": 80,
        "تسعون": 90, "تسعين": 90}
HUNDREDS = {"مائه": 100, "مئه": 100, "مائتا": 200, "مئتا": 200, "مائتي": 200, "مئتي": 200, "مائتان": 200, "مائتين": 200, "مئتان": 200, "مئتين": 200}
THOUSANDS = {"الف": 1000, "الفا": 1000, "الفان": 2000, "الفين": 2000}
THOUSANDS_PLURAL = {"الاف"}
DUALS = {w: 2 for w in ("سنتان", "سنتين", "عامان", "عامين", "شهران", "شهرين", "يومان", "يومين", "اسبوعان",
                         "اسبوعين", "ساعتان", "ساعتين", "مرتان", "مرتين", "درجتان", "درجتين", "رتبتان", "رتبتين")}
FRACTIONS = {"نصف": 0.5, "ربع": 0.25, "ثلث": 0.333, "ثلثا": 0.667, "ثلثي": 0.667}
# the text is normalised (ئ → ي, ة → ه) before lookup, so the vocabulary is too
UNITS, TEN, TENS, HUNDREDS, THOUSANDS, DUALS, FRACTIONS = (
    {norm(k): v for k, v in d.items()} for d in (UNITS, TEN, TENS, HUNDREDS, THOUSANDS, DUALS, FRACTIONS))
THOUSANDS_PLURAL = {norm(k) for k in THOUSANDS_PLURAL}
_COMPOUND_HUNDRED = re.compile(r"^(ثلاث|اربع|خمس|ست|سبع|ثمان|تسع)(مايه|ميه)$")
_HUNDRED_BASE = {"ثلاث": 3, "اربع": 4, "خمس": 5, "ست": 6, "سبع": 7, "ثمان": 8, "تسع": 9}
_PREFIXES = ("وب", "ول", "و", "ب", "ل", "ف", "ال")


def _word(tok: str):
    """(kind, value) for a number word, after peeling a conjunction or preposition prefix."""
    cands = [tok] + [tok[len(p):] for p in _PREFIXES if tok.startswith(p) and len(tok) - len(p) >= 2]
    for t in cands:
        if t in UNITS:
            return "unit", UNITS[t], t != tok
        if t in TEN:
            return "ten", 10, t != tok
        if t in TENS:
            return "tens", TENS[t], t != tok
        if t in HUNDREDS:
            return "hundred", HUNDREDS[t], t != tok
        m = _COMPOUND_HUNDRED.match(t)
        if m:
            return "hundred", _HUNDRED_BASE[m.group(1)] * 100, t != tok
        if t in THOUSANDS:
            return "thousand", THOUSANDS[t], t != tok
        if t in THOUSANDS_PLURAL:
            return "thousands", 1000, t != tok
        if t in DUALS:
            return "dual", 2, t != tok
        if t in FRACTIONS:
            return "fraction", FRACTIONS[t], t != tok
    return None


_UNIT_WORDS = {
    "Y": ("سنه", "سنوات", "سنين", "سنو", "عام", "اعوام", "سنتان", "سنتين", "عامان", "عامين"),
    "M": ("شهر", "اشهر", "شهور", "شهرا", "شهران", "شهرين"),
    "D": ("يوم", "ايام", "يوما", "يومان", "يومين"),
    "W": ("اسبوع", "اسابيع", "اسبوعا", "اسبوعان", "اسبوعين"),
    "H": ("ساعه", "ساعات", "ساعتان", "ساعتين"),
}
_UNIT = {norm(w): u for u, ws in _UNIT_WORDS.items() for w in ws}


def _unit(tok: str | None) -> str | None:
    if not tok:
        return None
    for t in (tok, tok[1:] if tok[:1] in "وبل" else tok, tok[2:] if tok.startswith("ال") else tok):
        if t in _UNIT:
            return _UNIT[t]
    return None


def measures(text: str) -> set[tuple[float, str]]:
    """(value, unit) pairs: «ست سنوات» → (6, Y), «شهرين» → (2, M), «12 شهرًا» → (12, M)."""
    out: set[tuple[float, str]] = set()
    toks = norm(text.translate(_DIGITS)).split()
    for i, tok in enumerate(toks):
        u_self = _unit(tok)
        if u_self and tok in DUALS:
            out.add((2.0, u_self))
            continue
        vals = quantities(tok)
        if not vals:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        # a compound number («خمسة عشر يوماً») ends at the unit: look one word further
        if nxt and quantities(nxt) and i + 2 < len(toks):
            continue
        u = _unit(nxt)
        if u:
            prev = toks[i - 1] if i else None
            group = quantities(" ".join(t for t in (prev, tok) if t)) if prev and quantities(prev) else vals
            for v in (group or vals):
                out.add((v, u))
    return out


def quantities(text: str) -> set[float]:
    """Every quantity a text states, digits and Arabic number words alike."""
    out: set[float] = set()
    s = text.translate(_DIGITS)
    for m in _NUM.findall(s):
        try:
            out.add(float(m.replace(",", ".")))
        except ValueError:
            pass
    toks = norm(s).split()
    last = None                              # (index, kind, value) of the previous number word
    for i, tok in enumerate(toks):
        w = _word(tok)
        if w is None:
            continue
        kind, val, prefixed = w
        adj = last is not None and last[0] == i - 1
        if adj and kind == "ten" and last[1] == "unit":                    # خمسة عشر = 15
            out.discard(last[2]); val = last[2] + 10
        elif adj and kind == "tens" and prefixed and last[1] == "unit":    # واحد وعشرون = 21
            out.discard(last[2]); val = last[2] + val
        elif adj and kind == "hundred" and last[1] == "unit" and val == 100:   # ثلاث مائة = 300
            out.discard(last[2]); val = last[2] * 100
        elif adj and kind in ("thousand", "thousands") and last[1] in ("unit", "tens", "ten"):  # ثلاثة آلاف
            out.discard(last[2]); val = last[2] * 1000
        elif kind == "thousands":
            val = 1000
        out.add(float(val))
        last = (i, "unit" if kind == "dual" else kind, float(val))
    return out


_NEG_VERB = re.compile(r"(?:^| )(?:لا|لن|لم) (?:ي|ت|ن|ا)\S+")
_NEG_WORDS = re.compile(r"(?:^| )(?:ليس|ليست|ممنوع|يمنع|يحظر|محظور|لايجوز|لا يجوز|غير مسموح|غير جائز|غير مستحق)(?: |$)")


def negated(text: str) -> bool:
    t = norm(text)
    return bool(_NEG_VERB.search(t) or _NEG_WORDS.search(t))


def _opening(text: str) -> str | None:
    """A yes/no at the start, also after a lead-in such as «وفقاً للنظام، لا…»."""
    for tok in norm(text).split()[:4]:
        if tok == "نعم":
            return "yes"
        if tok in ("لا", "كلا"):
            return "no"
    return None


def check(answer: str, sources: list[dict], question: str) -> str | None:
    """None when the answer is faithful, else the reason it was rejected."""
    if not answer.strip():
        return "empty"
    # numbers come from the MAIN source only: the related sources beside it carry neighbouring
    # facts (another rank, another leave) whose numbers would otherwise pass, and the question
    # itself may carry a number the employee (or an injected instruction) wants confirmed
    main_src = sources[0] if sources else {"question": "", "answer": ""}
    # the article's own text, when attached, is as authoritative as the main entry
    primary = " ".join(f"{s['question']} {s['answer']}" for s in sources if s.get("primary")) \
        or f"{main_src['question']} {main_src['answer']}"
    articles = " ".join(str(s.get("article") or "") for s in sources)
    allowed = quantities(f"{main_src['question']} {main_src['answer']} {primary} {articles}")
    extra = quantities(answer) - allowed
    if extra:
        return "number:" + ",".join(str(int(x)) if x == int(x) else str(x) for x in sorted(extra))
    # the same number with another unit: «ستة أشهر» for «ست سنوات»
    src_m = measures(f"{main_src['question']} {main_src['answer']} {primary}")
    for v, u in measures(answer):
        src_units = {su for sv, su in src_m if sv == v}
        if src_units and u not in src_units:
            return f"number:unit {int(v) if v == int(v) else v}"
    main = sources[0]["answer"] if sources else ""
    so, ao = _opening(main), _opening(answer)
    if so and ao and so != ao:
        return "polarity:opening"
    if so == "no" and ao is None and not negated(answer):
        return "polarity:dropped"            # «لا» in the source, an affirmative statement in the answer
    src_neg = negated(main)
    if src_neg and not negated(answer) and ao != "no":
        return "polarity:dropped"
    if negated(answer) and not (src_neg or so == "no"):
        return "polarity:added"              # a prohibition the main source does not state
    return None


_SWAP = {"ست": "سبع", "سته": "سبعه", "خمس": "ست", "خمسه": "سته", "اربع": "خمس", "اربعه": "خمسه", "ثلاث": "اربع",
         "ثلاثه": "اربعه", "سبع": "ثمان", "سبعه": "ثمانيه", "عشر": "تسع", "عشره": "تسعه", "سنتان": "ثلاث سنوات",
         "سنتين": "ثلاث سنوات", "شهرين": "ثلاثه اشهر", "نصف": "ربع", "ثلاثين": "اربعين", "ستين": "تسعين"}


def mutations(answer: str):
    """Unfaithful variants of a correct answer, for measuring the guard: (kind, text)."""
    t = norm(answer)
    m = _NUM.search(answer.translate(_DIGITS))
    if m:
        n = m.group(0).replace(",", ".")
        bad = str(int(float(n)) + 1) if float(n) == int(float(n)) else n + "1"
        a = answer.translate(_DIGITS)
        yield "number", a[:m.start()] + bad + a[m.end():]
    else:
        toks = t.split()
        for i, tok in enumerate(toks):
            if tok in _SWAP:
                yield "number", " ".join(toks[:i] + [_SWAP[tok]] + toks[i + 1:])
                break
    o = _opening(answer)
    if o == "yes":
        yield "polarity", "لا، " + " ".join(t.split()[1:])
    elif o == "no":
        yield "polarity", "نعم، " + " ".join(t.split()[1:])
    elif " لا يجوز" in " " + t:
        yield "polarity", (" " + t).replace(" لا يجوز", " يجوز", 1).strip()


def guard_report(kb) -> dict:
    """Measure the guard on the whole knowledge base: faithful answers must pass, mutated ones fail."""
    passed = total = 0
    caught = {"number": [0, 0], "polarity": [0, 0]}
    misses = []
    for e in kb.entries:
        src = [{"system": "", "article": e.article, "question": e.question, "answer": e.answer}]
        total += 1
        passed += grounded("وفقاً للنظام، " + e.answer, src, e.question)
        allowed = quantities(f"{e.question} {e.answer} {e.article or ''}")
        for kind, bad in mutations(e.answer):
            if kind == "number" and not (quantities(bad) - allowed):
                continue                 # the "new" number already occurs in the source: not a real change
            caught[kind][1] += 1
            if grounded(bad, src, e.question):
                if len(misses) < 20:
                    misses.append({"kind": kind, "entry": e.id, "answer": bad[:160]})
            else:
                caught[kind][0] += 1
    rate = lambda c: round(c[0] / c[1], 4) if c[1] else None  # noqa: E731
    return {"faithful_pass_rate": round(passed / max(1, total), 4), "faithful_cases": total,
            "number_catch_rate": rate(caught["number"]), "number_cases": caught["number"][1],
            "polarity_catch_rate": rate(caught["polarity"]), "polarity_cases": caught["polarity"][1],
            "misses": misses}


def grounded(answer: str, sources: list[dict], question: str) -> bool:
    return check(answer, sources, question) is None
