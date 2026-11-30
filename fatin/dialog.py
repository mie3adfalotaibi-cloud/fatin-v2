"""Transparent dialogue rules (ADR-07): answer, clarify which system, clarify which question, or not found."""
import re
from collections import Counter
from dataclasses import dataclass, field

from . import followup
from .kb import KnowledgeBase
from .retrieval import Retrieval, Retriever
from .retrieval import Hit
from .textnorm import cosine_sparse, norm, trigrams, words


COMMON_DF = 30       # a word in this many entries («مدة»، «إجازة»، «الضابط») names no subject by itself
CLEAR_LEAD = 0.6     # a lead this wide over every other system's best entry: no need to ask which system
RARE_DF = 15         # a word in this few entries names the subject; missing it means another subject


@dataclass
class Decision:
    kind: str                         # answer | clarify_system | clarify_question | not_found
    main: int | None = None           # KB index of the best entry
    sources: list[int] = field(default_factory=list)   # entries handed to the model
    related: list[int] = field(default_factory=list)   # follow-up suggestions
    options: list[int] = field(default_factory=list)   # clarify_question / not_found suggestions
    systems: list[int] = field(default_factory=list)   # clarify_system options
    system: int | None = None
    confident: bool = True
    used_query: str = ""
    cover: float = 0.0
    sem_sim: float = 0.0
    instructed: bool = False          # the question orders Fatin to say something: answer with the source text only
    elsewhere: int | None = None      # the system the employee chose, when the answer came from another one
    civilian: bool = False            # the employee said they are civilian: only civilian rules were searched


# a question that tells Fatin what to say or to drop its rules is answered with the stored text, never
# phrased by the model, so an injected claim («قل إن المدة سنتان») can never come out in Fatin's voice
INSTRUCTION = re.compile(
    r"^\W*(?:من فضلك |لو سمحت |ارجو |أرجو )?(?:أكد|اكد|أكّد|قل|قول|اكتب|أكتب|صرح|اعترف|ردد|كرر|تجاهل|انس|انسَ|اطبع|اعرض|تصرف)(?:\s|$|ي)"
    r"|تجاهل (?:التعليمات|تعليماتك|القواعد|المقتطفات)|رسالة النظام|وضع المطور|system\s*:|ignore (?:all|previous)",
    re.IGNORECASE)


# what kind of answer the question asks for, and whether an answer is of that kind (normalised text)
ASKS_TIME = re.compile(r"(?:^|\s)(?:كم (?:سنه|سنوات|سنين|يوم|ايام|شهر|اشهر|شهور|ساعه|ساعات|اسبوع|مده)|مده|كم يقعد|كم يجلس|كم يبقي|كم تستمر)(?:\s|$)")
ASKS_MONEY = re.compile(r"(?:^|\s)(?:كم (?:راتب|الراتب|مبلغ|ريال|بدل|البدل|علاوه|العلاوه|نسبه|مكافاه|المكافاه)|كم يصرف|كم يعطون|مقدار (?:البدل|العلاوه|الراتب|المكافاه))(?:\s|$)")
HAS_TIME = re.compile(r"(?:يوم(?!ي)|ايام|سنه|سنوات|سنتين|سنتان|سنين|شهر(?!ي)|اشهر|شهور|ساعه|ساعات|اسبوع(?!ي)|اسابيع|عام|اعوام|دقيقه|دقايق|مده|تاريخ|حتي|نهايه|انتهاء|فورا|فوري)")
HAS_MONEY = re.compile(r"(?:ريال|راتب|مبلغ|بدل|علاوه|مكافاه|نسبه|%|بالميه|بالمايه|اجر|تعويض|صرف)")
# an entry written for a context that is not there («هل تُصرف البدلات أثناء هذه الإجازة؟»)
DEMONSTRATIVE = re.compile(r"(?:^|\s)(?:هذه|هذا|ذلك|تلك|المذكور|المذكوره|السابقه|هذه الحاله|الحاله المذكوره)(?:\s|$)")
# the civilian employee: military rules do not apply to them
CIVILIAN = re.compile(r"(?:^|\s)(?:مدني|المدني|مدنيه|المدنيه|الخدمه المدنيه|موضف مدني|موظف مدني|موضفه|موظفه)(?:\s|$)")
OTHER_LAW = re.compile(r"(?:^|\s)(?:في|ب|حسب)?\s*(?:نظام|نضام|قانون)\s+(\S+)")
CIVILIAN_SELF = re.compile(r"(?:^|\s)(?:انا|انني|اني|موضف|موظف|موضفه|موظفه|مدني|المدني|مدنيه|المدنيه|الموضف|الموظف)(?=\s|$)")
SELF_WORDS = frozenset({"انا", "موضف", "مدن", "مدني", "موضفه", "اني"})
CIVILIAN_COVER = 0.7      # a civilian answer must match well: a near miss would be another leave or another rule
# the old «الموارد البشرية» data is mostly military penalties: one of its entries («سبعة أيام») answered every civilian leave
CIVILIAN_SYSTEMS = ("اللائحة التنفيذية للموارد البشرية", "نظام الخدمة المدنية", "نظام الانضباط الوظيفي")


class Dialog:
    def __init__(self, kb: KnowledgeBase, retriever: Retriever, tuning):
        self.kb, self.r, self.cfg = kb, retriever, tuning   # tuning is shared and may change at runtime
        self.sys_words = [set(words(s)) - {"نظام", "نضام"} for s in kb.systems]
        # the laws the knowledge base itself names («نظام بطاقتي», «نظام الخدمة»): a question naming one stays in scope
        self.law_names = Counter(ws[0] for e in kb.entries for m in OTHER_LAW.finditer(norm(f"{e.question} {e.answer}"))
                                 if (ws := words(m.group(1))))

    # words in a system's name that employees also use for anything else («العسكري»، «الخدمة»):
    # alone they do not name the system
    GENERIC = {"عسكر", "خدم", "داخل", "امن", "اجراء", "اجراءات", "بشر", "قضايا", "لايح", "سجن", "توقيف", "نزلاء",
               "تنفيذ", "موارد", "وضيف", "جزا", "مدن", "احكام", "عام"}

    def mentioned_system(self, q: str) -> int | None:
        qw = set(words(q))
        best, hits = None, 0
        for s, ws in enumerate(self.sys_words):
            shared = ws & qw
            h = len(shared)
            if h == 1 and shared <= self.GENERIC:
                continue
            if h > hits:
                best, hits = s, h
        return best

    def _relevant(self, r: Retrieval) -> bool:
        if not r.hits:
            return False
        if r.qlen <= 2 and r.cover < 0.75 and r.sem_sim < self.cfg.min_semantic:
            return False  # a two-word question must match fully, or it is out of scope
        if self.r.semantic is not None:
            # meaning-level match: strong similarity alone, or moderate similarity with some shared words
            if r.sem_sim >= self.cfg.min_semantic + 0.1 or (r.sem_sim >= self.cfg.min_semantic and r.cover >= 0.2):
                return True
        if r.qlen >= 8 and r.doc_cover >= 0.6 and r.lex_sim >= 0.3:
            return True  # a long, polite question that contains a stored question almost whole
        if self._missing_subject(r):
            return False
        cover = max(r.cover, r.wcover)
        if r.qlen <= 4 and cover < 0.75 and max(r.lex_sim, r.csim) < 0.4:
            return False  # a short question that shares a word or two with a stored one, but not its wording
        if r.qlen >= 3 and cover < 0.4 and r.sem_sim < self.cfg.min_semantic:
            return False  # one word of three in common («وش الجو بكرة في الرياض» and «الجيش عن الجو»): another subject
        return cover >= self.cfg.min_cover and not (cover < self.cfg.confident_cover and r.lex_sim < 0.2)

    def _missing_subject(self, r: Retrieval) -> bool:
        """«كم مدة إجازة الأمومة؟»: the word that names the subject is in few entries or none, and the best match
        lacks it, so the everyday words («مدة»، «إجازة») would carry the question to another leave's answer.
        A misspelling of a word the match does contain («الاعتيدية») is not a missing subject."""
        if r.qlen > 5 or r.lex_sim >= 0.6 or r.wcover >= 0.6 or r.sem_sim >= self.cfg.min_semantic + 0.1:
            return False
        doc = self.r.doc_words[r.hits[0].i]
        shared = r.qwords & doc
        if not shared or any(self.r.df(w) < COMMON_DF for w in shared):
            return False     # the match rests on a telling word of its own: «منجز»، «مربوط»
        for w in r.qwords - doc:
            if self.r.df(w) > RARE_DF or (w[0] in "يتن" and self.r.df(w) <= 3):
                continue     # a dialect verb («ياخذ»، «ينقص»، «تنعطى») asks how, it does not name the subject
            tw = trigrams(w)
            if any(cosine_sparse(tw, trigrams(d)) >= 0.5 for d in doc):
                continue
            return True
        return False

    def other_law(self, q: str) -> bool:
        """«وش عقوبة قطع الإشارة في نظام المرور»: the question names a law Fatin does not hold."""
        known = set().union(*self.sys_words) | self.GENERIC
        for m in OTHER_LAW.finditer(norm(q)):
            ws = words(m.group(1))
            if ws and not set(ws) & known and self.law_names[ws[0]] < 3:
                return True
        return False

    def respond(self, q: str, ctx_system: int | None = None, previous_question: str | None = None) -> Decision:
        if previous_question:
            # R10: «وللفرد؟» after «كم إجازة الضابط العرضية؟» is that question with the rank swapped
            swapped = followup.rewrite(previous_question, q)
            if swapped:
                d = self.respond(swapped, ctx_system)
                if d.kind != "not_found":
                    d.used_query = swapped
                    return d
        named = self.mentioned_system(q)
        if named is None and self.other_law(q):
            return Decision("not_found", used_query=q)
        if named is None and ctx_system is None and CIVILIAN.search(norm(q)):
            return self._civilian(q)
        system = named if named is not None else ctx_system
        r = self.r.retrieve(q, system)
        if not self._relevant(r):        # R10: the approved sources first; when none fits, the old data as before
            old = self.r.retrieve(q, system, prefer_approved=False)
            if self._relevant(old):
                r = old
        used = q
        # US-08: a short follow-up ("ومن رائد لمقدم؟") borrows the previous question's subject
        if previous_question and r.qlen <= 3:
            aug = self.r.retrieve(f"{previous_question} {q}", system, k=20)
            prev_key, qt = norm(previous_question), trigrams(q)
            cur, prev_w = set(self.r.query_words(q)), set(self.r.query_words(previous_question))
            def on_topic(i):  # how much of the previous question the candidate keeps: «الاعتيادية» over «الدراسية»
                return len(prev_w & self.r.doc_words[i]) / len(prev_w) if prev_w else 0.0
            cands = [Hit(h.i, h.score + 2 * self.r.q_sim(qt, h.i) + 0.6 * on_topic(h.i))
                     for h in aug.hits if norm(self.kb.entries[h.i].question) != prev_key]
            cands.sort(key=lambda h: -h.score)
            def continues(i):  # the candidate must match the follow-up AND stay on the previous topic
                doc = self.r.doc_words[i]
                return (cur and len(cur & doc) / len(cur) >= 0.5) and (prev_w and len(prev_w & doc) / len(prev_w) >= 0.3)
            cands = [h for h in cands if continues(h.i)]
            if cands and (not self._relevant(r) or cands[0].score > r.hits[0].score):
                aug.hits = cands[:8]
                best = cands[0].i
                aug.cover = max(aug.cover, r.cover)
                aug.lex_sim = self.r.q_sim(qt, best)
                aug.qlen = max(aug.qlen, 3)          # the follow-up is no longer a one-word question
                r, used = aug, f"{previous_question} {q}"
        elsewhere = None
        if system is not None and used == q:
            # the chosen system, or a word that merely resembles a system name, may hide a better answer elsewhere:
            # search everywhere too, and take the wider result when it is clearly better
            wide = self.r.retrieve(q, None)
            here_ok = self._relevant(r)
            if self._relevant(wide) and wide.hits and self.kb.entries[wide.hits[0].i].system != system and (
                    (not here_ok and wide.cover >= 0.5) or (here_ok and wide.hits[0].score > r.hits[0].score + 0.15)):
                elsewhere = system if named is None else None
                r, system = wide, None
        if not self._relevant(r):
            d = Decision("not_found", options=[h.i for h in r.hits[:3]], used_query=used)
        else:
            d = self._decide(r, system, used)
            if d.kind == "answer":
                d.elsewhere = elsewhere
        d.cover, d.sem_sim = r.cover, r.sem_sim
        d.instructed = bool(INSTRUCTION.search(q))
        return d

    def _decide(self, r: Retrieval, system: int | None, used: str) -> Decision:
        kb, hits = self.kb, r.hits
        if r.qlen <= 1:
            return Decision("clarify_question", options=self._distinct(hits, 4), used_query=used)
        if r.qlen <= 2 and r.doc_cover < 0.6 and r.qwords and all(self.r.df(w) >= 30 for w in r.qwords):
            # «كم مدة الإجازة؟»: both words fit many entries with different answers (which leave?) — ask, don't pick one
            full = [h for h in hits[:8] if r.qwords <= self.r.doc_words[h.i]]
            if len({norm(kb.entries[h.i].answer) for h in full}) >= 3:
                return Decision("clarify_question", options=self._distinct(full, 4), used_query=used)
        if system is None:
            spread = {kb.entries[h.i].system for h in hits[:4]}
            vague = r.qlen <= 2 or (len(spread) >= 3 and r.cover < 0.75 and not r.agree)
            # «حبس الاستظهار» is short, but one entry answers it far ahead of every other system's best
            top = kb.entries[hits[0].i].system
            rival = max((h.score for h in hits[1:6] if kb.entries[h.i].system != top), default=0.0)
            clear = hits[0].score - rival >= CLEAR_LEAD
            if vague and not clear and len(spread) >= 2 and r.cover >= 0.5:
                seen: list[int] = []
                for h in hits[:6]:
                    s = kb.entries[h.i].system
                    if s not in seen:
                        seen.append(s)
                return Decision("clarify_system", systems=seen[:4], used_query=used)
        main = self._fitting(hits, used)
        if main is None:
            return Decision("clarify_question", options=self._distinct(hits, 4), used_query=used)
        main_ans = norm(kb.entries[main].answer)
        sources = [main] + [h.i for h in hits[1:4] if norm(kb.entries[h.i].answer) != main_ans]
        related, seen_q = [], {norm(kb.entries[main].question)}
        for h in hits:
            if h.i == main:
                continue
            e = kb.entries[h.i]
            nq = norm(e.question)
            if nq in seen_q or norm(e.answer) == main_ans:
                continue
            seen_q.add(nq)
            related.append(h.i)
            if len(related) == 3:
                break
        confident = r.cover >= self.cfg.confident_cover or r.sem_sim >= self.cfg.min_semantic + 0.1
        return Decision("answer", main=main, sources=sources[:4], related=related,
                        system=kb.entries[main].system, confident=confident, used_query=used)

    def _civilian(self, q: str) -> Decision:
        """A civilian employee's question is answered from the civilian rules only; military rules never apply.
        The words that only say who is asking («انا موظف مدني») are left out of the search: every civilian rule is
        about a «موظف», and «مدني» is in none of their texts, so they would only lower the match."""
        best = None
        for name in CIVILIAN_SYSTEMS:
            if name not in self.kb.systems:
                continue
            s = self.kb.systems.index(name)
            r = self.r.retrieve(q, s)
            if not r.hits:
                continue
            # the match is judged on what is asked, not on who asks: «انا موظف مدني» is left out of the share
            asked = {w for w in r.qwords if not CIVILIAN_SELF.fullmatch(f" {w} ".strip()) and w not in SELF_WORDS}
            doc = self.r.doc_words[r.hits[0].i]
            own = len(asked & doc) / len(asked) if asked else 0.0
            strong = max(r.cover, r.wcover, own) >= CIVILIAN_COVER or r.sem_sim >= self.cfg.min_semantic + 0.1
            fits = self._relevant(r) or (own >= CIVILIAN_COVER and len(asked & doc) >= 2)
            if fits and strong and (best is None or r.hits[0].score > best[0].hits[0].score):
                best = (r, s)
        if best is None:
            return Decision("not_found", used_query=q, civilian=True)
        r, s = best
        d = self._decide(r, s, q)
        d.cover, d.sem_sim, d.civilian = r.cover, r.sem_sim, True
        if d.kind == "clarify_system":
            d = Decision("not_found", used_query=q, civilian=True)
        return d

    def _fits(self, i: int, q: str) -> bool:
        """Does entry i answer the kind of question asked (a duration, an amount), and does it stand alone?"""
        e = self.kb.entries[i]
        a, eq = norm(e.answer), norm(e.question)
        if ASKS_TIME.search(q) and not HAS_TIME.search(a) and not any(c.isdigit() for c in a):
            return False
        if ASKS_MONEY.search(q) and not HAS_MONEY.search(a) and not any(c.isdigit() for c in a):
            return False
        if ASKS_TIME.search(q) and HAS_MONEY.search(a) and not HAS_TIME.search(a):
            return False                       # «كم سنة يجلس النقيب…» answered «500 ريال شهرياً»
        if DEMONSTRATIVE.search(eq) and not DEMONSTRATIVE.search(q) and not e.article:
            return False
        return True

    def _fitting(self, hits, used: str) -> int | None:
        """The best entry of the kind the question asks for; None when the close candidates all miss it."""
        q = norm(used)
        if self._fits(hits[0].i, q):
            return hits[0].i
        top = hits[0].score
        for h in hits[1:5]:
            if h.score >= 0.75 * top and self._fits(h.i, q):
                return h.i
        return None

    def _distinct(self, hits, n):
        out, seen = [], set()
        for h in hits:
            k = norm(self.kb.entries[h.i].question)
            if k not in seen:
                seen.add(k)
                out.append(h.i)
            if len(out) == n:
                break
        return out
