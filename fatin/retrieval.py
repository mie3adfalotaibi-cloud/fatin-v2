"""Hybrid retrieval: word BM25 + character BM25 + semantic vectors, fused by reciprocal rank,
then re-ranked by similarity to the stored question (ADR-02)."""
import hashlib
import logging
import math
import os
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .kb import KnowledgeBase
from .textnorm import STOP, article_in, cosine_sparse, grams, norm, trigrams, words

log = logging.getLogger("fatin.retrieval")
RRF_K = 60


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = [len(d) for d in docs]
        self.avg = sum(self.len) / max(1, len(self.len))
        df = Counter(t for d in self.tf for t in d)
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.inv: dict[str, list[int]] = defaultdict(list)
        for i, d in enumerate(self.tf):
            for t in d:
                self.inv[t].append(i)

    def search(self, q: list[str], k: int, allow=None) -> list[tuple[int, float]]:
        sc: dict[int, float] = defaultdict(float)
        for t in set(q):
            idf = self.idf.get(t)
            if idf is None:
                continue
            for i in self.inv[t]:
                if allow is not None and not allow(i):
                    continue
                f = self.tf[i][t]
                sc[i] += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg))
        return sorted(sc.items(), key=lambda x: -x[1])[:k]


class SemanticIndex:
    """Unit-normalised embedding matrix. Vectors are cached on disk per entry and content hash,
    so editing one entry re-embeds only that entry."""

    def __init__(self, embedder, ids: list[str], texts: list[str], cache_dir: Path, model: str):
        self.embedder = embedder
        slug = "".join(ch if ch.isalnum() else "-" for ch in model)
        cache = cache_dir / f"vectors-{slug}.npz"
        hashes = [hashlib.sha256(t.encode()).hexdigest()[:16] for t in texts]
        known: dict[tuple[str, str], np.ndarray] = {}
        if cache.exists():
            try:
                z = np.load(cache, allow_pickle=False)
                known = {(i, h): v for i, h, v in zip(z["ids"], z["hashes"], z["m"])}
            except (OSError, ValueError, KeyError):
                log.warning("vector cache unreadable, rebuilding")
        missing = [n for n, key in enumerate(zip(ids, hashes)) if key not in known]
        if missing:
            log.info("embedding %d of %d entries with %s (first run only; the service opens when this finishes)",
                     len(missing), len(texts), model)
            for start in range(0, len(missing), 64):
                batch = missing[start:start + 64]
                vecs = embedder.embed([texts[n] for n in batch])
                for n, v in zip(batch, vecs):
                    v = np.asarray(v, dtype=np.float32)
                    known[(ids[n], hashes[n])] = v / (np.linalg.norm(v) + 1e-9)
                done = start + len(batch)
                log.info("search index: %d / %d (%d%%)", done, len(missing), done * 100 // len(missing))
        self.m = np.stack([known[k] for k in zip(ids, hashes)]) if ids else np.zeros((0, 1), dtype=np.float32)
        if missing:
            self._save(cache, ids, hashes)

    def _save(self, cache: Path, ids, hashes):
        # a private temp file per process, then an atomic rename: workers starting together never
        # read a half-written cache or remove each other's file; a failed write only costs a re-embed later
        tmp = cache.with_name(f"{cache.stem}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp.npz")
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            np.savez(tmp, ids=np.array(ids), hashes=np.array(hashes), m=self.m)
            os.replace(tmp, cache)
        except OSError as exc:
            log.warning("could not write the vector cache (%s); the index itself is fine", exc)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def search(self, q: str, k: int, allow=None) -> list[tuple[int, float]]:
        v = np.asarray(self.embedder.embed([q])[0], dtype=np.float32)
        v /= np.linalg.norm(v) + 1e-9
        sims = self.m @ v
        order = np.argsort(-sims)
        out = []
        for i in order:
            i = int(i)
            if allow is None or allow(i):
                out.append((i, float(sims[i])))
                if len(out) == k:
                    break
        return out


@dataclass
class Hit:
    i: int
    score: float


@dataclass
class Retrieval:
    hits: list[Hit]
    cover: float = 0.0          # share of the question's words found in the best entry
    lex_sim: float = 0.0        # trigram similarity between question and best stored question
    sem_sim: float = 0.0        # cosine similarity of the best entry (0 when embeddings are off)
    agree: int = 0              # how many rankers put the best entry first
    qlen: int = 0
    doc_cover: float = 0.0      # share of the best stored question's words found in the question
    qwords: frozenset = frozenset()   # the question's search words
    wcover: float = 0.0         # cover weighted by each word's rarity in the knowledge base
    csim: float = 0.0           # similarity of the content words alone, without the question template
    rankers: list[str] = field(default_factory=list)


_QTYPE = [
    ("qty", ("كم", "مقدار", "قيمه", "عدد", "نسبه")),
    ("when", ("متي",)),
    ("who", ("من", "مين", "الجهه", "جهه")),
    ("how", ("كيف", "طريقه", "خطوات", "اليه", "الاجراء", "اجراءات")),
    ("why", ("لماذا", "ليش", "لم")),
    ("what", ("ماهو", "ماهي", "وش", "ايش", "المقصود", "تعريف", "عرف", "اشرح", "وضح", "هو", "هي")),
]
_YN = ("هل", "يجوز", "ينفع", "يمكن", "يقدر", "اقدر", "نقدر", "تقدر", "ممكن", "يحق", "يصلح")


def bare(ws: list[str]) -> list[str]:
    """Each word, plus its form without a joined preposition or conjunction: «لبدل» also as «بدل»."""
    out = []
    for w in ws:
        out.append(w)
        if len(w) >= 4 and w[0] in "لبكوف" and not w.startswith("لل"):
            out.append(w[1:])
    return out


def qtype(text: str) -> str | None:
    """What kind of answer a question asks for: a quantity, a time, a party, a procedure, a reason, yes/no.
    Dialect puts the question word anywhere («المكافأة كم تكون؟»), so the whole question is scanned."""
    toks = norm(text).split()
    if toks and toks[0] in _YN:
        return "yn"
    for name, keys in _QTYPE:
        if any(t in keys for t in toks[:10]):
            return name
    return "yn" if any(t in _YN for t in toks[:3]) else None


SOURCED_BONUS = 0.05
SUPERSEDED_PENALTY = 0.5     # an old entry an approved source answers differently (kb/build_kb.py)
# R10, the institution's decision (02/11/2026): the approved sources answer first and the old data is the fallback.
# An approved entry that matches the question almost as well as the best old one takes its place.
APPROVED_MARGIN = 0.6
APPROVED_COVER = 0.75        # …and holds at least this share of the words the best old entry holds
APPROVED_LIST_WEIGHT = 0.3   # weight of the approved-only search list in the fusion
APPROVED_SIM_GAP = 0.0       # …and its wording at least as close to the question as the old entry's
COVER_TIE = 0.12             # how close a score counts as a tie for _full_cover_first
# «كم اجازة الفرد العرضية»: the rank or category named in the question decides between the officers' and the
# individuals' rules; an entry from the other category's law steps back
OFFICER_WORDS = frozenset({"ضابط", "ضباط", "ملازم", "نقيب", "رائد", "مقدم", "عقيد", "عميد", "لواء", "فريق"})
INDIVIDUAL_WORDS = frozenset({"فرد", "افراد", "جندي", "جنود", "عريف", "وكيل", "رقيب", "رقباء", "صف"})
OFFICER_SYSTEMS = frozenset({"نظام خدمة الضباط"})
INDIVIDUAL_SYSTEMS = frozenset({"نظام الأفراد", "اللائحة التنفيذية لنظام خدمة الأفراد"})
CIVILIAN_SYSTEMS = frozenset({"اللائحة التنفيذية للموارد البشرية", "نظام الخدمة المدنية", "نظام الانضباط الوظيفي"})
OTHER_CATEGORY_PENALTY = 0.8


def category_of(qwords) -> str | None:
    o, i = bool(set(qwords) & OFFICER_WORDS), bool(set(qwords) & INDIVIDUAL_WORDS)
    return "officer" if o and not i else "individual" if i and not o else None


class Retriever:
    def __init__(self, kb: KnowledgeBase, embedder=None, cache_dir: Path | None = None, model: str = ""):
        self.kb = kb
        ents = kb.entries
        # an entry is found by any of its question's wordings; the article number is a search term
        self.w_index = BM25([bare(words(e.question)) * 2 + bare([w for v in e.variants for w in words(v)]) + bare(words(e.answer))
                             + words(kb.systems[e.system]) + ([f"ماده{e.article}"] if e.article else []) for e in ents])
        self.g_index = BM25([grams(f"{' '.join(e.questions)} {e.answer} {kb.systems[e.system]}") for e in ents])
        self.q_tris = [[trigrams(q) for q in e.questions] for e in ents]
        # the same wordings without their question template («كيف يتم…», «ما هو…»): what they are about
        self.c_tris = [[trigrams(" ".join(words(q))) for q in e.questions] for e in ents]
        self.q_tri = [t[0] for t in self.q_tris]
        self.doc_words = [set(bare(words(f"{' '.join(e.questions)} {e.answer} {kb.systems[e.system]}"))) for e in ents]
        self.q_words = [set(words(e.question)) for e in ents]
        self.q_types = [qtype(e.question) for e in ents]
        # an approved source (a source pack or an official article) comes before the old data on a near tie
        self.approved = [("sourced" in e.flags or e.source == "official") for e in ents]
        self.sourced = [SOURCED_BONUS if ok else -SUPERSEDED_PENALTY if "superseded" in e.flags else 0.0
                        for ok, e in zip(self.approved, ents)]
        self.approved_ids = [i for i, ok in enumerate(self.approved) if ok]
        sysname = kb.systems
        self.category = ["officer" if sysname[e.system] in OFFICER_SYSTEMS else
                         "individual" if sysname[e.system] in INDIVIDUAL_SYSTEMS else
                         "civilian" if sysname[e.system] in CIVILIAN_SYSTEMS else None for e in ents]
        self.vocab = set().union(*self.doc_words) if ents else set()
        self.semantic = None
        if embedder is not None:
            try:
                self.semantic = SemanticIndex(embedder, [e.id for e in ents], [e.index_text for e in ents], cache_dir or Path("."), model)
            except Exception as exc:  # model server down: keep serving with lexical search only
                log.warning("semantic index unavailable, lexical only: %s", exc)

    def _fit(self, want: str | None, i: int) -> float:
        """«كم تكون المكافأة؟» is answered by «ما مقدار المكافأة؟», not by «هل تُصرف المكافأة؟»."""
        if not want or want == "yn":
            return 0.0
        have = self.q_types[i]
        if have == want:
            return 0.1
        return -0.15 if have == "yn" else 0.0

    def c_sim(self, ct, i: int) -> float:
        return max(cosine_sparse(ct, t) for t in self.c_tris[i])

    def q_sim(self, qt, i: int) -> float:
        """Similarity to the closest wording of entry i's question."""
        return max(cosine_sparse(qt, t) for t in self.q_tris[i])

    def query_words(self, q: str) -> list[str]:
        """words(q), plus a one-letter proclitic (و ف ب ل ك) peeled off when only the bare word is known:
        «لعقيد» → «عقيد», «وبعدها» → «بعد» (a stop word, dropped). Unknown words are left as they are."""
        out = []
        for w in words(q):
            if len(w) >= 4 and w[0] in "وفبلك":
                bare = w[1:]
                if bare in STOP and w not in self.vocab:
                    continue
                # «لسجين»: the bare form when the knowledge base knows it better than the joined one
                if bare in self.vocab and (w not in self.vocab or self.df(bare) > 3 * self.df(w)):
                    w = bare
            out.append(w)
        return out

    def _approved_first(self, ranked: list, uq: set, qt=None, ct=None) -> list:
        """The best old entry gives way to the best approved one when that one answers nearly as well: about as
        high a score, most of the words the old one holds, and wording about as close to the question's."""
        if not ranked or self.approved[ranked[0].i]:
            return ranked
        best_old = ranked[0]
        held = len(uq & self.doc_words[best_old.i])
        old_sim = max(self.q_sim(qt, best_old.i), self.c_sim(ct, best_old.i)) if qt is not None else 0.0
        for h in ranked[1:]:
            if not self.approved[h.i]:
                continue
            sim = max(self.q_sim(qt, h.i), self.c_sim(ct, h.i)) if qt is not None else 0.0
            if h.score >= best_old.score - APPROVED_MARGIN and len(uq & self.doc_words[h.i]) >= APPROVED_COVER * held \
                    and sim >= old_sim - APPROVED_SIM_GAP:
                return [Hit(h.i, max(h.score, best_old.score + 0.01))] + [x for x in ranked if x.i != h.i]
        return ranked

    def _full_cover_first(self, ranked: list, uq: set) -> list:
        """A near tie at the top goes to the entry holding every word of the question: «نوط الخدمة العسكرية»
        is the article on that medal, not a regulation item that mentions medals and military rank only."""
        if len(ranked) < 2 or not uq or uq <= self.doc_words[ranked[0].i]:
            return ranked
        top = ranked[0]
        for h in ranked[1:4]:
            if h.score < top.score - COVER_TIE:
                break
            if uq <= self.doc_words[h.i] and self.approved[h.i] and self.approved[top.i]:   # between approved texts
                return [Hit(h.i, top.score + 0.01)] + [x for x in ranked if x.i != h.i]
        return ranked

    def df(self, w: str) -> int:
        return len(self.w_index.inv.get(w, ()))

    def retrieve(self, q: str, system: int | None = None, k: int = 8, prefer_approved: bool = True) -> Retrieval:
        """prefer_approved=False: the search as before R10, the old data on equal terms (the fallback)."""
        allow = None if system is None else (lambda i: self.kb.entries[i].system == system)
        qw = self.query_words(q)
        art = article_in(q)
        if art:
            qw.append(f"ماده{art}")
        lists = {"words": self.w_index.search(qw, 50, allow), "chars": self.g_index.search(grams(q), 50, allow)}
        # the approved sources get a list of their own, so 3,000 old entries cannot crowd them out of the shortlist
        ok = (lambda i: self.approved[i] and (allow is None or allow(i)))
        approved = self.w_index.search(qw, 20, ok)
        sem_scores: dict[int, float] = {}
        if self.semantic is not None:
            try:
                sem = self.semantic.search(q, 50, allow)
                lists["semantic"] = sem
                sem_scores = dict(sem)
            except Exception as exc:
                log.warning("semantic search failed, lexical only: %s", exc)
        fused: dict[int, float] = defaultdict(float)
        for res in lists.values():
            for rank, (i, _) in enumerate(res):
                fused[i] += 1 / (RRF_K + rank)
        for rank, (i, _) in enumerate(approved if prefer_approved else ()):   # the approved sources' own list, lighter
            fused[i] += APPROVED_LIST_WEIGHT / (RRF_K + rank)
        qt = trigrams(q)
        ct = trigrams(" ".join(qw))
        want = qtype(q)
        shortlist = sorted(fused.items(), key=lambda x: -x[1])[:30]
        listed = {i for i, _ in shortlist}       # approved candidates join the shortlist without adding to their fused score
        if prefer_approved:
            shortlist += [(i, fused.get(i, 0.0)) for i, _ in approved[:10] if i not in listed]
        uq = set(self.query_words(q))
        share = (lambda i: len(uq & self.doc_words[i]) / len(uq)) if uq else (lambda i: 0.0)
        cat = category_of(uq)
        other = (lambda i: OTHER_CATEGORY_PENALTY if cat and self.category[i] and self.category[i] != cat else 0.0)
        ranked = sorted(        # «إيداع» and «مبلغ» together beat «مبلغ» in a question worded the same way
            (Hit(i, s * 30 + 0.4 * self.q_sim(qt, i) + 0.8 * self.c_sim(ct, i) + sem_scores.get(i, 0.0)
                 + self._fit(want, i) + 0.15 * share(i) + self.sourced[i] - other(i)) for i, s in shortlist),
            key=lambda h: -h.score,
        )
        reranked = (self._approved_first(ranked, uq, qt, ct) if prefer_approved else ranked)[:k]
        reranked = self._full_cover_first(reranked, uq)
        r = Retrieval(reranked, qlen=len(uq), rankers=list(lists), qwords=frozenset(uq))
        if reranked:
            best = reranked[0].i
            r.cover = len(uq & self.doc_words[best]) / len(uq) if uq else 0.0
            # the same share weighted by how telling each word is: «عذر» and «فصل» count more than «يوم»;
            # a word the knowledge base has never seen counts most, so off-topic questions stay out
            top = max(self.w_index.idf.values(), default=1.0)
            weight = {w: self.w_index.idf.get(w, top) for w in uq}
            total = sum(weight.values())
            r.wcover = sum(weight[w] for w in uq & self.doc_words[best]) / total if total else 0.0
            r.doc_cover = len(uq & self.q_words[best]) / len(self.q_words[best]) if self.q_words[best] else 0.0
            r.lex_sim = self.q_sim(qt, best)
            r.csim = self.c_sim(ct, best)
            r.sem_sim = sem_scores.get(best, 0.0)
            r.agree = sum(1 for res in lists.values() if res and res[0][0] == best)
        return r
