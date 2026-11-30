"""In-memory view of the active knowledge base, built from the database by each worker."""
import json
from dataclasses import dataclass
from pathlib import Path

from .textnorm import unit

STARTERS = Path(__file__).resolve().parent.parent / "kb" / "starters.json"


@dataclass(frozen=True)
class Entry:
    id: str
    system: int
    topic: str
    article: int | None
    question: str
    answer: str
    flags: tuple[str, ...]
    source: str
    index_text: str
    variants: tuple[str, ...] = ()

    @property
    def questions(self) -> tuple[str, ...]:
        return (self.question, *self.variants)


@dataclass
class KnowledgeBase:
    entries: list[Entry]
    systems: list[str]
    suggested: list[list[int]]       # per system: entry indexes shown as starter questions
    entry_counts: list[int]
    by_id: dict[str, int]
    version: int = 0
    article_text: dict[tuple[int, int], int] = None   # (system, article) -> entry holding the article's own text

    @classmethod
    def from_rows(cls, rows: list[dict], systems: list[str], suggestions: dict[str, list[str]], version: int = 0):
        pos = {s: i for i, s in enumerate(systems)}
        entries = []
        for r in rows:
            if r["system"] not in pos:
                continue
            ctx = f"{unit(r['system'])} {r['article']}" if r["article"] else (r["topic"] or "")
            variants = tuple(r.get("variants") or ())
            alt = (" | " + " | ".join(variants)) if variants else ""
            entries.append(Entry(r["id"], pos[r["system"]], r["topic"] or "", r["article"], r["question"], r["answer"],
                                 tuple(r["flags"]), r.get("source", "import"),
                                 f"{r['system']} | {ctx} | {r['question']} | {r['answer']}{alt}", variants))
        by_id = {e.id: i for i, e in enumerate(entries)}
        counts = [0] * len(systems)
        for e in entries:
            counts[e.system] += 1
        suggested = [[by_id[x] for x in suggestions.get(s, []) if x in by_id][:5] for s in systems]
        article_text = {}
        for i, e in enumerate(entries):
            if e.article and "article_text" in e.flags:
                held = article_text.get((e.system, e.article))
                if held is None or e.source == "official" or entries[held].source != "official":
                    article_text[(e.system, e.article)] = i     # an imported official text wins over a stored copy
        return cls(entries, systems, suggested, counts, by_id, version, article_text)

    def article_of(self, i: int) -> int | None:
        """The entry holding the text of the article entry i comes from (None when unknown or i itself)."""
        e = self.entries[i]
        j = (self.article_text or {}).get((e.system, e.article)) if e.article else None
        return None if j == i else j

    def public_entry(self, i: int) -> dict:
        e = self.entries[i]
        return {"id": e.id, "system": self.systems[e.system], "article": e.article, "unit": unit(self.systems[e.system]),
                "question": e.question}


def load_starters(kb: "KnowledgeBase", path: Path = STARTERS) -> dict:
    """The welcome screen's roles, topics and questions (kb/starters.json). Each question names the entry
    it is answered from; one whose entry is gone is dropped, so a suggestion never leads nowhere."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"personas": [], "topics": [], "top": {}, "questions": {}}

    def item(eid, text=None):
        if eid not in kb.by_id:
            return None
        e = kb.entries[kb.by_id[eid]]
        return {"id": eid, "q": text or e.question, "system": kb.systems[e.system]}

    questions = {}
    for persona, topics in raw.get("questions", {}).items():
        questions[persona] = {t: [x for x in (item(*q) for q in qs) if x] for t, qs in topics.items()}
    named = {q[0]: q[1] for p in raw.get("questions", {}).values() for qs in p.values() for q in qs}
    top = {p: [x for x in (item(eid, named.get(eid)) for eid in ids) if x] for p, ids in raw.get("top", {}).items()}
    return {"personas": raw.get("personas", []), "topics": raw.get("topics", []), "top": top, "questions": questions}
