"""Official article texts from the institution's template (python -m fatin import-articles <file>).

The table has one row per article, with these headings (the order does not matter; extra columns are ignored):

  النظام · رقم المادة · الباب أو الفصل · نص المادة · اللائحة التنفيذية · تاريخ آخر تعديل · أداة التعديل ·
  رابط المصدر · المراجع · حالة الاعتماد

Only rows marked approved («معتمد») enter the knowledge base; the others are listed in the report and left out.
Each approved row becomes the entry «ما هي المادة (N) في <النظام>؟» holding the article's text, marked as the
article's own text, so every answer drawn from that article can show it as its source.
"""
import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

from .textnorm import norm

COLUMNS = {
    "system": "النظام", "article": "رقم المادة", "chapter": "الباب أو الفصل", "text": "نص المادة",
    "regulation": "اللائحة التنفيذية", "amended": "تاريخ آخر تعديل", "instrument": "أداة التعديل",
    "url": "رابط المصدر", "refs": "المراجع", "status": "حالة الاعتماد",
}
REQUIRED = ("system", "article", "text", "status")
APPROVED = {norm(w) for w in ("معتمد", "معتمدة", "معتمده", "اعتمد", "نعم", "approved", "yes")}
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
MAX_TEXT = 20000


@dataclass
class Row:
    line: int
    system: str
    article: int
    text: str
    chapter: str = ""
    amended: str | None = None
    note: str = ""


@dataclass
class Parsed:
    rows: list[Row] = field(default_factory=list)
    pending: list[tuple[int, str]] = field(default_factory=list)     # (line, why it was left out)
    errors: list[tuple[int, str]] = field(default_factory=list)


def read_table(path: Path) -> list[dict]:
    """CSV (UTF-8, with or without BOM; comma, semicolon or tab) or Excel (.xlsx, when openpyxl is installed)."""
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        try:
            import openpyxl
        except ImportError as exc:
            raise ValueError("لقراءة ملفات Excel ثبّت openpyxl، أو احفظ الجدول بصيغة CSV UTF-8 وأعد المحاولة") from exc
        ws = openpyxl.load_workbook(path, read_only=True, data_only=True).active
        it = ws.iter_rows(values_only=True)
        head = [str(h or "").strip() for h in next(it, [])]
        return [{h: ("" if v is None else str(v)) for h, v in zip(head, r)} for r in it]
    raw = path.read_bytes()
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("الملف ليس بترميز UTF-8. احفظه من Excel بصيغة «CSV UTF-8» وأعد المحاولة") from exc
    head = content.split("\n", 1)[0]          # the heading row decides the separator (cells may span lines)
    delimiter = max(",;\t", key=head.count)
    return list(csv.DictReader(io.StringIO(content), delimiter=delimiter))


def _key(h: str) -> str:
    return norm(h).replace(" ", "")


def parse(table: list[dict]) -> Parsed:
    out = Parsed()
    if not table:
        out.errors.append((1, "الجدول فارغ"))
        return out
    have = {_key(h): h for h in table[0].keys() if h}
    cols = {k: have.get(_key(v)) for k, v in COLUMNS.items()}
    missing = [COLUMNS[k] for k in REQUIRED if not cols[k]]
    if missing:
        out.errors.append((1, "أعمدة مطلوبة غير موجودة: " + "، ".join(missing)))
        return out
    get = lambda r, k: " ".join(str(r.get(cols[k]) or "").split()) if cols[k] else ""   # noqa: E731
    seen: dict[tuple[str, int], int] = {}
    for n, r in enumerate(table, start=2):                   # line 1 is the heading
        if not any(str(v or "").strip() for v in r.values()):
            continue
        system, num, text = get(r, "system"), get(r, "article").translate(_DIGITS), str(r.get(cols["text"]) or "").strip()
        if not system:
            out.errors.append((n, "النظام فارغ")); continue
        if not num.isdigit() or not 0 < int(num) < 10000:
            out.errors.append((n, f"رقم المادة غير صالح: «{get(r, 'article')}»")); continue
        if len(text) < 10:
            out.errors.append((n, "نص المادة فارغ أو قصير جداً")); continue
        if len(text) > MAX_TEXT:
            out.errors.append((n, f"نص المادة أطول من {MAX_TEXT} حرف؛ قسّمه أو راجعه")); continue
        if norm(get(r, "status")) not in APPROVED:
            out.pending.append((n, f"{system}، المادة {num}: حالة الاعتماد «{get(r, 'status') or 'فارغة'}»")); continue
        key = (norm(system), int(num))
        if key in seen:
            out.errors.append((n, f"المادة {num} من {system} مكررة (السطر {seen[key]})")); continue
        seen[key] = n
        regulation = str(r.get(cols["regulation"]) or "").strip() if cols["regulation"] else ""
        if regulation:
            text = f"{text}\n\nاللائحة التنفيذية: {regulation}"
        provenance = "؛ ".join(f"{COLUMNS[k]}: {get(r, k)}" for k in ("instrument", "url", "refs") if get(r, k))
        out.rows.append(Row(n, system, int(num), text, get(r, "chapter"), get(r, "amended") or None, provenance))
    return out


_LABEL = re.compile(r"^\s*(?:[\d٠-٩]+\s*[.)\-]|[أ-ي]\s*[-.)]|هـ\s*[-.)]|[أ-ي]\s*\)|-)\s*")
# «ثالث عشر: نوط (الحج): …»: the ordinal says where the item sits, the words after it say what it is about
_ORDINAL = re.compile(r"^\s*(?:(?:أول|ثاني|ثالث|رابع|خامس|سادس|سابع|ثامن|تاسع|عاشر)اً?|(?:حادي|ثاني|ثالث|رابع|خامس|سادس|سابع|ثامن|تاسع) عشر)\s*[:\-]\s*")


def passages(text: str, limit: int = 300) -> list[tuple[str, str]]:
    """An article in searchable pieces: (lead, text). A long article with a list is split by item, each item
    keeping the article's opening line («الإجازة المرضية:»), so «كم مدة الإجازة المرضية للفرد؟» meets the
    paragraph that answers it instead of a long article that mentions it once."""
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    if not lines:
        return []
    # an added article («المادة 53 مكرراً:») printed inside its base article is a piece of its own
    cut = [i for i, l in enumerate(lines) if re.match(r"^المادة\s*\(?\s*\d+\s*\)?\s*مكرر", l)]
    if cut:
        bounds = [0] + cut + [len(lines)]
        out = []
        for a, b in zip(bounds, bounds[1:]):
            if a < b:
                out += passages("\n".join(lines[a + (1 if a in cut else 0):b]), limit)
        return out
    intro = lines[0] if len(lines) > 1 and lines[0].endswith((":", ":-", "-:", "：")) and len(lines[0]) < 220 else ""
    items = lines[1:] if intro else lines
    if len(text) <= limit:
        groups = ["\n".join(items)]
    else:
        groups, cur = [], ""
        for it in items:
            if cur and len(cur) + len(it) > limit:
                groups.append(cur); cur = it
            else:
                cur = f"{cur}\n{it}".strip()
        if cur:
            groups.append(cur)
    out = []
    for g in groups:
        body = f"{intro}\n{g}" if intro else g
        first = _ORDINAL.sub("", _LABEL.sub("", g.split("\n", 1)[0]))
        head = intro.rstrip(":- ") if intro and len(intro) <= 60 else ""
        if intro and (t := re.match(r"^([^:،.()]{3,50}):\s", intro)):
            head = t.group(1)                            # «بدل الترحيل: تنفيذاً للمادة (28)…:» → «بدل الترحيل»
        m = re.match(r"^([^:،.]{3,60}):", first)
        lead = m.group(1) if m else " ".join(first.split()[:14]) + ("…" if len(first.split()) > 14 else "")
        if head and head not in lead:
            lead = f"{head}: {lead}"
        out.append((lead.strip(), body))
    return out


def import_rows(store, parsed: Parsed, by=None) -> dict:
    stats = {"added": 0, "updated": 0, "same": 0}
    for row in parsed.rows:
        _, outcome = store.kb_put_article(row.system, row.article, row.text, by=by, chapter=row.chapter,
                                          effective_date=row.amended, note=row.note)
        stats[outcome] += 1
    return stats


def template(path: Path):
    """An empty table with the headings and one example row, for the people who fill it in."""
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS.values())
        w.writerow(["نظام السجن والتوقيف", "1", "", "(انسخ نص المادة كما ورد في المصدر الرسمي)", "", "", "", "", "", "مسودة"])
