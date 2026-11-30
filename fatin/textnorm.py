"""Arabic text normalisation shared by indexing, retrieval and evaluation."""
import json
import re
from pathlib import Path

_DIAC = re.compile(r"[ً-ْـ]")
_PUNCT = re.compile(r"[^\w\s]")
_STRETCH = re.compile(r"([اوي])\1+")
_ARTICLE = re.compile(r"الماد[ةه]\s*(?:رقم\s*)?\(?\s*(\d+)")

STOP = set(
    "ما ماهي ماهو ماهى وشو ايش هي هو هل في من على عن الى إلى او أو و ثم كيف متى وش ايش اي أي لو اذا إذا "
    "مين كم يتم يكون التي الذي اللي هذا هذه ذلك تلك مع بعد قبل لا لم لن قد كل بين عند "
    "ابي ابغى اقدر ممكن حاب اعرف لي ومن وما وكم وهل وش طيب طيب، يعني انا اني احنا "
    # dialect filler around a question: «عندي استفسار لو سمحت بخصوص… بالضبط… عشان…»
    "عند عندي استفسار سؤال سمحت بخصوص لازم عشان علشان يبي تبي يبغى بالضبط له لها فيه فيها "
    # words shared by the whole knowledge base: they match everything, so they tell nothing apart
    "السعودي السعودية سعودي سعودية المملكة العربية".split()
)
_PREFIXES = ("وبال", "وال", "بال", "كال", "فال", "لل", "ال")
_SUFFIXES = ("ات", "ون", "ين", "ها", "هم", "يه", "ه", "ي")
# a feminine noun with a possessive (اجازتي، بطاقته، خدمتهم) must meet its plain form (اجازه، بطاقه، خدمه)
_POSSESSIVE = ("تهما", "تهم", "تها", "تنا", "تكم", "تك", "ته", "تي")


_TANWEEN_ALIF = re.compile(r"(?<=\w)(?:اً|ًا)(?!\w)")


_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def norm(s: str) -> str:
    s = s.translate(_DIGITS)          # «المادة ٩٤» is «المادة 94»: Arabic-Indic and Persian digits as Latin
    s = _TANWEEN_ALIF.sub("", s)     # «مبلغاً» is «مبلغ»: the alif only carries the tanween
    s = _DIAC.sub("", s)
    s = re.sub("[إأآٱ]", "ا", s)
    s = s.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    s = s.replace("ظ", "ض")         # the most common typing confusion (الظابط، نضام): merged on both sides
    s = _STRETCH.sub(r"\1", s)      # a long vowel typed twice («غااب»، «زييارة») is one letter
    s = _PUNCT.sub(" ", s)
    return " ".join(s.split())


STOP = {norm(w) for w in STOP} | STOP      # compare in normalised form: "إلى" → "الي", "على" → "علي"


def stem(w: str) -> str:
    for p in _PREFIXES:
        if w.startswith(p) and len(w) - len(p) >= 3:
            w = w[len(p):]
            break
    for suf in _POSSESSIVE:
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)]
    for suf in _SUFFIXES:
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            w = w[: -len(suf)]
            break
    return w


def _load_lexicon(path: Path) -> dict[str, list[str]]:
    """Colloquial → standard Arabic (kb/lexicon.json), applied to questions and knowledge alike."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8")).get("words", {})
    except (OSError, ValueError):
        return {}
    return {norm(k): norm(v).split() for k, v in raw.items() if norm(k) and " " not in norm(k)}


LEXICON = _load_lexicon(Path(__file__).resolve().parent.parent / "kb" / "lexicon.json")


def words(s: str) -> list[str]:
    out = []
    for w in norm(s).split():
        if w not in LEXICON and len(w) > 3 and w[0] in "وفل" and w[1:] in LEXICON:
            w = w[1:]                   # «وغبت»، «فيفصلونه»: the joined conjunction hides a known word
        for t in LEXICON.get(w, (w,)):
            if len(t) > 1 and t not in STOP and not (len(t) > 3 and t[0] in "وف" and t[1:] in STOP):
                out.append(stem(t))     # «ومتى»، «وكيف»: a joined question word is still a question word
    return out


def grams(s: str, n: int = 4) -> list[str]:
    out = []
    for w in norm(s).split():
        w = f"_{w}_"
        out += [w[i:i + n] for i in range(max(1, len(w) - n + 1))]
    return out


def trigrams(s: str) -> dict[str, int]:
    v: dict[str, int] = {}
    for w in norm(s).split():
        if w in STOP:
            continue
        w = f" {w} "
        for i in range(len(w) - 2):
            g = w[i:i + 3]
            v[g] = v.get(g, 0) + 1
    return v


def cosine_sparse(a: dict[str, int], b: dict[str, int]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(x * b.get(g, 0) for g, x in a.items())
    na = sum(x * x for x in a.values()) ** 0.5
    nb = sum(y * y for y in b.values()) ** 0.5
    return dot / (na * nb)


def article_in(s: str) -> int | None:
    m = _ARTICLE.search(s.translate(_DIGITS))
    return int(m.group(1)) if m else None


# A regulation numbered by item («البند الخامس») rather than by article: its numbers read «البند N», not «المادة N».
ITEM_SYSTEMS = frozenset({"اللائحة التنفيذية لنظام خدمة الأفراد", "اللائحة التنظيمية لنظام الأنواط العسكرية"})


def unit(system: str) -> str:
    return "البند" if system in ITEM_SYSTEMS else "المادة"
