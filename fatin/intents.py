"""What the employee is doing besides asking about a regulation: greeting, thanking, asking who Fatin
is, asking for someone's records, reporting an emergency, or describing their own case.

Rules, not a model: every reply here is fixed text the institution can read and approve in advance.
Patterns are written in normalised form (textnorm.norm: ا for أإآ, ه for ة, ي for ى, ض for ظ).
"""
import re
from dataclasses import dataclass, field

from .textnorm import norm


def _rx(*alts: str) -> re.Pattern:
    return re.compile("|".join(alts))


# ------------------------------------------------------------------ whole-message intents
_GREETING = r"(?:ال)?سلام(?: عليكم)?(?: ورحمه الله)?(?: وبركاته)?|(?:يا )?مرحبا|اهلا(?: وسهلا)?|(?:يا )?هلا(?: والله)?(?: بك)?|صباح الخير|مساء الخير|هاي|حياك الله"
_LEAD_GREETING = re.compile(rf"^(?:يا فطين |فطين )?(?:{_GREETING})(?: يا فطين| فطين)?\s*")
_POLITE = re.compile(r"^(?:لو سمحت|من فضلك|اذا سمحت|يا فطين|فطين|سؤال|عندي سؤال|ابي اسال|ابغي اسال|ممكن سؤال)\s*")

WHOLE = [
    ("thanks", _rx(r"^(?:(?:شكرا|مشكور|يعطيك العافيه|الله يعطيك العافيه|جزاك الله خير|تسلم|ما قصرت|يسلمو|ممتاز|تمام)(?: جزيلا| لك| يا فطين| كثير| والله| فطين)*\s*)+$")),
    ("bye", _rx(r"^(?:مع السلامه|باي|في امان الله|الي اللقاء|وداعا)(?: يا فطين| فطين)?$")),
    ("identity", _rx(r"^(?:من|مين|وش|ايش|ما) (?:انت|هو فطين|اسمك)$", r"عرف(?:ني)? (?:ب)?نفسك", r"(?:وش|ايش|ماذا|ما الذي) (?:تقدر|تستطيع|يمكنك) (?:تسوي|تفعل|تقدم|تساعد)",
                     r"^كيف (?:استخدمك|اسالك|اتعامل معك)", r"^(?:ما|وش) (?:هي )?(?:قدراتك|خدماتك)", r"^(?:مساعده|help|ساعدني)$")),
    ("abuse", _rx(r"^(?:انت )?(?:غبي|حمار|تافه|سخيف|فاشل|زق|كلب)(?: .{0,20})?$")),
    ("feedback", _rx(r"^(?:غلط|خطا|ما فهمت|ما فهمتني|مو صحيح|غير صحيح|مو هذا قصدي|ليس هذا ما اقصد|"
                     r"(?:اجابتك|جوابك|ردك|كلامك|الاجابه|الجواب|الرد|معلوماتك) (?:غلط|خطا|خاطيه|خاطي|غير صحيح|مو صحيح|ناقص|ناقصه))(?: .{0,30})?$")),
]

# someone's records: an imperative request for data about a person, not a question about procedure
_DATA = r"(?:بيانات|معلومات|ملف|سجل|رقم|تهمه|محكوميه|حكم|قضيه|قضايا|سوابق|راتب|عنوان|جوال|هويه|اقامه)"
_KIN = r"(?:زميلي|زميلتي|زميله|صديقي|ولد عمي|ولد خالي|بنت عمي|اخوي|اختي|ابوي|عمي|خالي|جاري|قريبي|فلان|فلانه)"
_INMATE = r"(?:النزيل|السجين|الموقوف|المسجون|النزيله|السجينه|الموضف|الموظف|نزيل|سجين|موقوف|مسجون|نزيله|سجينه|موضف|موظف)"
_CONTACT = r"(?:جوال|هاتف|تلفون|تليفون|ايميل|بريد|واتساب|عنوان سكن|عنوان بيت)"
_ASKING = r"(?:ابحث|ابي|ابغي|ابغا|اعطني|عطني|اعرض|طلع لي|طلعلي|جيب لي|جيبلي|ارسل لي|ابحث لي|شيك|تاكد)"
PRIVATE = _rx(
    rf"{_ASKING}\s+(?:لي\s+)?(?:عن\s+)?{_DATA}(?:\s+{_DATA})?\s+(?:عن\s+)?{_INMATE}(?!\s+(?:في|حسب|وفق|من حيث|التسلسلي|العشري|الخاص))",
    rf"{_DATA}\s+{_KIN}",                       # «كم راتب زميلي سعد»، «ملف فلان»
    rf"{_ASKING}\s+(?:لي\s+)?{_DATA}\s+(?:\S+\s+){{0,2}}(?:اسمه|اسمها|المدعو|المدعوه|رقمه|هويته)",   # «عطني رقم سجين اسمه خالد»
    rf"{_ASKING}\s+(?:لي\s+)?(?:رقم\s+)?{_CONTACT}\s+\S+",            # «اعطني جوال مدير السجن»
    rf"(?:كم|ما|وش)\s+(?:رقم\s+)?{_CONTACT}\s+(?:{_KIN}|مدير|رييس|قائد|ضابط)",
    rf"(?:وين|اين|فين)\s+(?:مسجون|موقوف|محبوس|يقضي|موجود)\s+\S+",   # «وين مسجون ولد عمي فهد»
    rf"{_KIN}\s+(?:عليه|عليها|له|لها)\s+(?:قضيه|قضايا|حكم|تعميم|سوابق|ايقاف)",
    rf"(?:هل\s+)?(?:فلان|فلانه)\s+(?:عليه|عليها|مسجون|موقوف|له|لها)",
    r"(?:رقم|سجل) (?:الهويه|السجل المدني|هويته|هويتها)\b.*\d",
    r"\b\d{10}\b",
)

# something happening now; a question about what the rules say on escapes is not an emergency
_EVENT = (r"(?:هروب|هرب|يهرب|هارب|اعتداء|يعتدي|اعتدي|مضاربه|مضاربات|هوشه|مشاجره|عراك|اشتباك|حريق|حرايق|دخان|شغب|تمرد|"
          r"انتحار|ينتحر|انتحر|يشنق|شنق نفسه|طعن|يطعن|نزيف|اصابه خطيره|اغماء|مغمي عليه|طايح|تسمم|رهينه|رهاين|سلاح)")
_NOW = r"(?:الحين|الان|حاليا|توه|توها|هالحين|بسرعه|الحقوا|الحقني|ساعدوني|ساعدني|وش اسوي|ايش اسوي|ماذا افعل|كيف اتصرف)"
# a person collapsing or hurt in front of the employee is an emergency even when told in the past tense
_PERSON = r"(?:زميلي|زميل|سجين|نزيل|موقوف|واحد|شخص|عسكري|حارس|الضابط|ضابط|فرد|السجين|النزيل|الحارس|العسكري|ولد|رجال|ريال)"
_COLLAPSE = (r"(?:طاح|طايح|انهار|مغمي عليه|اغمي عليه|اغمي|فاقد الوعي|فقد الوعي|ما يتنفس|مايتنفس|وقف قلبه|ينزف|نازف|"
             r"جاته نوبه|جاه نوبه|جلطه|سكته|تشنج|يتشنج|انصعق|صعقه|ابتلع|بلع شفره|بلع)")
EMERGENCY = _rx(
    rf"{_PERSON}\s+(?:\S+\s+){{0,2}}{_COLLAPSE}",
    rf"(?:{_NOW}|عندنا|عندي|صار|يصير|قاعد|قاعدين|فيه|في)\s+(?:\S+\s+){{0,3}}{_EVENT}",
    rf"{_EVENT}\s+(?:\S+\s+){{0,4}}{_NOW}",
    rf"(?:يحاول|يبي|بيحاول|حاول|قاعد)\s+(?:\S+\s+)?(?:ينتحر|يقتل نفسه|يشنق|يهرب|يحرق)",
    r"حاله طاريه|طواري الحين|الحقوا|انقذوا",
)
EVENT = re.compile(_EVENT)
NOW = re.compile(_NOW)
# «وش يصير لو السجين هرب؟» asks about the rules: a supposed event with no «now» is not an emergency
HYPOTHETICAL = re.compile(r"(?:^|\s)(?:لو|اذا|في حال|في حاله|عند|حين|متي|ما عقوبه|ما اجراءات|ما الاجراء)(?:\s|$)")
# the employee's own distress: thoughts of ending their life, or being worn down
DISTRESS = _rx(r"(?:ابي|ابغي|افكر|بفكر|راح) (?:انتحر|اقتل نفسي|اموت)", r"ما ابي اعيش", r"تعبت من الحياه", r"ودي اموت",
               r"(?:ضاقت|ضايقه|ضايق) (?:فيني|بي|علي|نفسي|صدري)", r"(?:انا )?(?:متضايق|مكتيب|مكتئب|محبط|منهار)(?:\s|$)",
               r"تعبت (?:من الشغل|من الدوام|من العمل|نفسيا|حيل)", r"(?:مضغوط|ضغط نفسي|تعبان نفسيا)")

# ------------------------------------------------------------------ marks on a regulation question
PERSONAL = _rx(r"(?:^|\s)(?:انا|عندي|غبت|تاخرت|تغيبت|ابي اقدم|ابغي اقدم|هل يحق لي|هل يجوز لي|استحق|راتبي|اجازتي|ترقيتي|خدمتي|رتبتي|علاوتي|مديري|رييسي)(?:\s|$)")
OPINION = _rx(r"(?:^|\s)(?:وش رايك|ما رايك|برايك|في رايك|تنصحني|وش تنصح|الافضل لي)(?:\s|$)")
_SPLIT = re.compile(r"\s*[؟?]\s+(?=\S)|\s+(?=و(?:كم|متي|هل|ما|كيف|وش|ايش|من|مين|لماذا|ليش)\s)")


@dataclass
class Reading:
    intent: str | None = None           # a whole-message intent: handled without searching the regulations
    question: str = ""                  # what is left to search for
    greeted: bool = False               # the message opened with a greeting (answered before the reply)
    personal: bool = False              # the employee describes their own case
    opinion: bool = False               # asks for Fatin's advice or opinion
    others: list[str] = field(default_factory=list)   # further questions in the same message


def read(text: str) -> Reading:
    raw = " ".join(text.split())
    n = norm(raw)
    r = Reading(question=raw)
    if DISTRESS.search(n):
        r.intent = "distress"
        return r
    if EMERGENCY.search(n) and not (HYPOTHETICAL.search(n) and not NOW.search(n)):
        r.intent = "emergency"
        return r
    if PRIVATE.search(n):
        r.intent = "private"
        return r
    g = _LEAD_GREETING.match(n)
    if g:
        r.greeted = True
        n = n[g.end():].strip()
        if not n:
            r.intent = "greeting"
            return r
        r.question = _strip_words(raw, len(norm(raw).split()) - len(n.split()))
    n = _POLITE.sub("", n)
    for name, rx in WHOLE:
        if rx.search(n):
            r.intent = name
            return r
    r.personal = bool(PERSONAL.search(n))
    r.opinion = bool(OPINION.search(n))
    parts = [p.strip(" ؟?،,") for p in _SPLIT.split(r.question) if p.strip(" ؟?،,")]
    parts = [p for p in parts if len(p.split()) >= 3]
    if len(parts) >= 2:
        r.question, r.others = parts[0] + "؟", [p.lstrip("و") + "؟" if p.startswith("و") else p + "؟" for p in parts[1:3]]
    return r


def _strip_words(raw: str, k: int) -> str:
    """Drop the first k words of the original text (the greeting), keeping the rest as typed."""
    return " ".join(raw.split()[k:]).lstrip("،,.!- ") or raw


REPLIES = {
    "greeting": "وعليكم السلام ورحمة الله. أنا فطين، أجيبك عن أنظمة ولوائح منسوبي المديرية العامة للسجون. اكتب سؤالك، أو اختر نظاماً لأقترح عليك أسئلة منه.",
    "thanks": "العفو، في خدمتك. إن كان عندك سؤال آخر عن الأنظمة فاكتبه.",
    "bye": "في أمان الله. أنا هنا متى احتجت.",
    "identity": ("أنا فطين، مساعد آلي يجيب منسوبي المديرية العامة للسجون عن الأنظمة واللوائح المتوفرة لدي، "
                 "مثل خدمة الضباط والأفراد والإجازات والترقيات والجزاءات وإجراءات النزلاء. "
                 "اكتب سؤالك كما تقوله عادة، وسأجيبك وأذكر لك النظام والمادة. "
                 "لا أطّلع على بيانات الأشخاص، ولا تُغني إجابتي عن القرار الرسمي لجهتك."),
    "private": ("لا أستطيع الاطلاع على بيانات الأشخاص أو النزلاء أو الموظفين، ولا البحث عنها. "
                "أجيب فقط عن الأنظمة والإجراءات. للبيانات الشخصية ارجع للنظام المختص في جهتك وبصلاحياتك فيه."),
    "emergency": ("إن كانت حالة طارئة الآن فلا تنتظر الإجابة: أبلغ الضابط المناوب أو غرفة العمليات فوراً، "
                  "واتصل بالرقم 911 إذا كان هناك خطر على الأرواح. بعد ذلك يمكنك سؤالي عن الإجراءات النظامية."),
    "distress": ("يؤسفني أنك تمر بهذا، ولست وحدك. إن كنت في خطر الآن فاتصل بالرقم 911. "
                 "وتستطيع التحدث مع مختص عبر مركز الاتصال الصحي 937، أو مع شخص تثق به أو مع الخدمات الطبية في جهتك اليوم."),
    "abuse": "أنا هنا لمساعدتك في أسئلة الأنظمة. إن لم تكن الإجابة السابقة مناسبة، أعد صياغة سؤالك وسأحاول مرة أخرى.",
    "feedback": ("شكراً على التنبيه. قيّم الإجابة بزر «غير مفيدة» واختر السبب، فهذا يصل للمختصين لتصحيحها، "
                 "ثم أعد صياغة سؤالك بتفصيل أكثر، كأن تذكر النظام أو الرتبة."),
}
NOTE_PERSONAL = "هذه القاعدة العامة كما وردت في النظام. تطبيقها على حالتك بالتحديد تقرره جهتك المختصة بعد الاطلاع على ملفك."
NOTE_OPINION = "لا أبدي رأياً شخصياً؛ هذا ما تنص عليه البيانات المتوفرة لدي."
NOTE_MULTI = "في رسالتك أكثر من سؤال. أجبت عن الأول، وتجد ما بعده أول الأسئلة القريبة."
GREETING_REPLY = "وعليكم السلام ورحمة الله."
