"""Chat orchestration and the per-worker engine.

Each worker process holds an in-memory index of the active knowledge base. Edits made from the
dashboard bump a version number in the database; every worker notices within a few seconds and
rebuilds its index in the background, without restarting or dropping requests.
"""
import json
from pathlib import Path
import logging
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

from .compose import self_contained
from .config import Settings
from .textnorm import norm, unit
from .forms import Forms, chat_reply as forms_reply
from .intents import EVENT, GREETING_REPLY, NOTE_MULTI, NOTE_OPINION, NOTE_PERSONAL, REPLIES, read
from .dialog import Decision, Dialog
from .kb import KnowledgeBase, load_starters
from .metrics import Metrics
from .evaluation import LEAK_MARKERS
from .grounding import check
from .prompting import NOT_FOUND_PHRASE, build_messages, clean_output, grounded
from .providers import ModelError, Provider, make_provider
from .retrieval import Retriever
from .storage import Store
from .tuning import Tuning

log = logging.getLogger("fatin.service")

NOTE_UNSTATED = "هذه الإجابة اجتهادية في البيانات وليست نصاً صريحاً في النظام، فتحقق منها قبل الاعتماد عليها."
NOTE_CONFLICT = "توجد في البيانات صياغة أخرى لهذه المعلومة، وهي قيد المراجعة."
NOTE_UNVERIFIED = "هذه الإجابة من بيانات سابقة لم تُطابق بعدُ بمصدر معتمد، فتحقق منها لدى جهتك قبل الاعتماد عليها."
NOTE_UNSURE = "لست متأكداً تماماً أن هذا ما تقصده؛ إن لم يكن، أعد صياغة السؤال أو اختر من الأسئلة القريبة."
NOTE_EXTRACTIVE = "عُرضت الإجابة كما وردت في البيانات لأن صياغتها الآلية لم تجتز فحص المطابقة."
NOTE_NO_MODEL = "عُرضت الإجابة كما وردت في البيانات لأن نموذج الصياغة غير متاح حالياً."
NOTE_BUSY = "عُرضت الإجابة كما وردت في البيانات لأن الطلبات كثيرة الآن."
NOTE_INSTRUCTED = "عُرض النص كما ورد في البيانات، لأن السؤال يطلب من فطين صيغة بعينها."

NOT_FOUND_CIVILIAN = ("لم أجد إجابة لسؤالك في الأنظمة المدنية المتوفرة لدي. لا أجيب الموظف المدني من الأنظمة العسكرية لأنها لا تنطبق عليه؛ "
                      "ارجع لإدارة الموارد البشرية في جهتك.")
TEXTS = {
    "clarify_system": "سؤالك قد يخص أكثر من نظام. أي نظام تقصد؟",
    "clarify_question": "وضّح لي أكثر حتى أعطيك الإجابة الصحيحة. هل تقصد أحد هذه الأسئلة؟",
    "not_found": "لم أجد إجابة موثوقة لهذا السؤال في الأنظمة المتوفرة لدي.",
}


@dataclass
class State:
    kb: KnowledgeBase
    retriever: Retriever
    dialog: Dialog


class Phrasings:
    """Answers the model phrased and the guard passed, by (kb version, question, entry, model). A new
    knowledge-base version changes the key, so an edited entry is never answered from an old phrasing."""

    def __init__(self, size: int):
        from collections import OrderedDict
        self.size, self._d, self._lock = size, OrderedDict(), threading.Lock()

    def get(self, key):
        if self.size <= 0:
            return None
        with self._lock:
            v = self._d.get(key)
            if v is not None:
                self._d.move_to_end(key)
            return v

    def put(self, key, text: str):
        if self.size <= 0:
            return
        with self._lock:
            self._d[key] = text
            self._d.move_to_end(key)
            while len(self._d) > self.size:
                self._d.popitem(last=False)


class Engine:
    def starters(self) -> dict:
        """The welcome screen's suggestions, checked against the knowledge base now in use."""
        kb = self.current().kb
        if getattr(self, "_starters", None) is None or self._starters[0] != kb.version:
            self._starters = (kb.version, load_starters(kb))
        return self._starters[1]

    def __init__(self, cfg: Settings, store: Store, provider: Provider | None):
        self.cfg, self.store, self.provider = cfg, store, provider
        self.tuning = Tuning.from_settings(cfg, store.get_settings())
        self.slots = threading.BoundedSemaphore(max(1, cfg.max_concurrent_generations))
        self.metrics = Metrics()
        self.phrasings = Phrasings(cfg.phrase_cache)
        self._swap = threading.Lock()
        self._reloading = threading.Lock()
        self._checked = time.time()
        self._watcher: threading.Thread | None = None
        self.state = self._build()

    @classmethod
    def build(cls, cfg: Settings, store: Store | None = None, provider: Provider | None = None) -> "Engine":
        store = store or Store(cfg.db_url, cfg.tz_offset_seconds)
        if store.kb_count() == 0 and (cfg.build_dir / "kb.jsonl").exists():
            log.info("knowledge base empty: importing %s and the approved official articles", cfg.build_dir)
            import_build(store, cfg)
            import_official(store)
        if provider is None:
            provider = make_provider(cfg)
        return cls(cfg, store, provider)

    def _build(self) -> State:
        version = self.store.kb_version()
        rows, systems, sugg = self.store.kb_active()
        kb = KnowledgeBase.from_rows(rows, systems, sugg, version)
        embedder = self.provider if (self.cfg.use_embeddings and self.provider is not None) else None
        retriever = Retriever(kb, embedder, self.cfg.build_dir, self.cfg.embed_model)
        log.info("index ready: %d entries, %d systems, version %s, semantic=%s",
                 len(kb.entries), len(systems), version, retriever.semantic is not None)
        return State(kb, retriever, Dialog(kb, retriever, self.tuning))

    def current(self) -> State:
        self.refresh()
        with self._swap:
            return self.state

    def start_watcher(self):
        """Each worker polls the database and rebuilds its index as soon as knowledge changes, so an
        edit made through any worker is served everywhere without waiting for the next question."""
        if self._watcher is not None or self.cfg.reload_check_seconds <= 0:
            return

        self._stop = threading.Event()

        def loop():
            while not self._stop.wait(self.cfg.reload_check_seconds):
                try:
                    self._poll(background=False)
                    self.maybe_purge()
                except Exception:
                    log.exception("knowledge watcher: check failed, retrying")
        self._watcher = threading.Thread(target=loop, name="fatin-kb-watcher", daemon=True)
        self._watcher.start()

    def stop_watcher(self):
        if self._watcher is not None:
            self._stop.set()
            self._watcher.join(timeout=5)
            self._watcher = None

    def maybe_purge(self, every_seconds: float = 86400) -> int | None:
        """Apply the retention policy once a day (shared across workers through the database)."""
        last = float(self.store.get_settings().get("last_purge") or 0)
        if time.time() - last < every_seconds:
            return None
        self.store.set_settings({"last_purge": time.time()})
        n = self.store.purge(self.cfg.retention_days, self.cfg.archive_days)
        if n:
            log.info("retention: purged %d conversations older than %d days", n, self.cfg.retention_days)
        return n

    def refresh(self, force: bool = False):
        """Cheap check for knowledge or settings changed by another worker (done by the watcher when running)."""
        if force:
            self._poll(background=False)
            return
        if self._watcher is not None:
            return
        now = time.time()
        if now - self._checked < self.cfg.reload_check_seconds:
            return
        self._poll(background=True)

    def _poll(self, background: bool):
        self._checked = time.time()
        overrides = self.store.get_settings()
        fresh = Tuning.from_settings(self.cfg, overrides)
        for k, v in fresh.as_dict().items():
            setattr(self.tuning, k, v)
        if self.provider is not None:
            self.provider.chat_model = self.tuning.chat_model
        if int(overrides.get("kb_version", 0)) != self.state.kb.version:
            if background:
                threading.Thread(target=self._reload, daemon=True).start()
            else:
                self._reload(wait=True)

    def _reload(self, wait: bool = False):
        if not self._reloading.acquire(blocking=wait):
            return                      # a rebuild is already running in this worker
        try:
            if self.store.kb_version() == self.state.kb.version:
                return                  # another caller already rebuilt while we waited
            st = self._build()
            with self._swap:
                self.state = st
        except Exception:
            log.exception("index rebuild failed; keeping the previous index")
        finally:
            self._reloading.release()


def import_build(store: Store, cfg: Settings, by=None) -> dict:
    build = cfg.build_dir
    entries = [json.loads(l) for l in (build / "kb.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    systems = json.loads((build / "systems.json").read_text(encoding="utf-8"))
    return store.import_kb(entries, systems, by)


OFFICIAL_TABLE = Path(__file__).resolve().parent.parent / "kb" / "official" / "articles-review.csv"


def import_official(store: Store, by=None, path: Path = OFFICIAL_TABLE) -> dict:
    """The approved rows of the official article table that ships with Fatin (kb/official/articles-review.csv).
    Rows still under review are left out; importing again changes only what changed."""
    if not path.exists():
        return {"approved_rows": 0}
    from . import articles
    parsed = articles.parse(articles.read_table(path))
    return {"approved_rows": len(parsed.rows), "pending": len(parsed.pending)} | articles.import_rows(store, parsed, by)


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def extractive(kb: KnowledgeBase, i: int) -> str:
    e = kb.entries[i]
    return self_contained(e.question, e.answer)


def source_view(kb: KnowledgeBase, i: int) -> dict:
    """What the employee can open under the answer: the article's own text when the knowledge base
    holds it, otherwise the stored answer as written. `official` is true only for an official text imported
    from the approved table (import-articles), never for an article's text kept in the older question data."""
    e, j = kb.entries[i], kb.article_of(i)
    if j is not None:
        t = kb.entries[j]
        return {"label": f"نص {unit(kb.systems[e.system])} {e.article}", "text": t.answer, "article_text": True, "official": t.source == "official"}
    if "article_text" in e.flags:
        return {"label": f"نص {unit(kb.systems[e.system])} {e.article}", "text": e.answer, "article_text": True, "official": e.source == "official"}
    return {"label": "نص المصدر", "text": e.answer, "article_text": False, "official": False}


def model_sources(kb: KnowledgeBase, d: Decision) -> list[dict]:
    """The main entry, then its article's text (both may supply numbers), then neighbouring entries."""
    order = [d.main]
    art = kb.article_of(d.main)
    if art is not None:
        order.append(art)
    order += [i for i in d.sources if i not in order]
    out = []
    for n, i in enumerate(order[:4]):          # fewer passages: a shorter prompt is read faster
        e = kb.entries[i]
        out.append({"system": kb.systems[e.system], "article": e.article, "question": e.question, "answer": e.answer,
                    "primary": n == 0 or i == art, "article_text": i == art or "article_text" in e.flags})
    return out


@dataclass
class Turn:
    """One question on its way to an answer: what was decided and what is still to be sent."""
    conv_id: int
    mid: int
    started: float
    question: str
    previous: str | None
    kb: KnowledgeBase
    d: Decision
    fallback: str = ""
    sources: list | None = None
    use_llm: bool = False
    cache_key: tuple | None = None
    text: str = ""
    ok: int | None = None
    done: bool = False
    partial: str = ""                  # what the model has written so far (kept if the employee stops)
    stopped: bool = False              # the employee stopped the answer, or the connection was cut
    cancel: threading.Event = field(default_factory=threading.Event)


def chat_begin(engine: Engine, user_id: int, question: str, conv_id: int | None,
               ctx_system: int | None, entry_id: str | None) -> tuple[Turn, list[str]]:
    """Search and decide (fast, no model). Returns the turn and the events to send at once."""
    st, store, tuning = engine.current(), engine.store, engine.tuning
    kb = st.kb
    if conv_id is None or not store.owns_conversation(user_id, conv_id):
        conv_id = store.new_conversation(user_id)
    previous = store.last_user_question(conv_id)
    store.add_message(conv_id, "user", question)
    started = time.time()

    reading = read(question) if not entry_id else None
    if reading and reading.intent:
        return _chat_turn(engine, st, conv_id, question, previous, reading.intent, ctx_system, started)
    if reading:
        fr = forms_reply(Forms(store), question)
        if fr is not None:
            return _forms_turn(engine, st, conv_id, question, previous, fr, started)
    asked = reading.question if reading else question
    d = decide(st, asked, ctx_system, previous, entry_id)
    engine.metrics.decision(d.kind)
    sysname = kb.systems[d.system] if d.system is not None else None
    base = {"conversation_id": conv_id, "kind": d.kind}
    if reading and reading.greeted:
        base["greeting"] = GREETING_REPLY
    metrics = {"cover": round(d.cover, 3), "sem_sim": round(d.sem_sim, 3), "used_query": d.used_query}
    if reading and reading.others and d.kind == "answer":
        # a second question in the same message: offered first among the related questions
        more = st.dialog.respond(reading.others[0], d.system, None)
        if more.kind == "answer" and more.main not in (d.main, *d.related):
            d.related = [more.main] + d.related[:2]

    if d.kind != "answer":
        text = TEXTS[d.kind]
        if d.kind == "not_found" and d.civilian:
            text = NOT_FOUND_CIVILIAN
        mid = store.add_message(conv_id, "bot", text, kind=d.kind, kb_ids=[kb.entries[i].id for i in d.options],
                                latency_ms=int((time.time() - started) * 1000), **metrics)
        turn = Turn(conv_id, mid, started, question, previous, kb, d, done=True)
        return turn, [sse("meta", {**base, "message_id": mid, "text": text,
                                   "systems": [{"index": s, "name": kb.systems[s]} for s in d.systems],
                                   "options": [kb.public_entry(i) for i in d.options]}),
                      sse("done", {"message_id": mid})]

    main = kb.entries[d.main]
    notes = []
    if "unstated" in main.flags:
        notes.append(NOTE_UNSTATED)
    if "conflict" in main.flags:
        notes.append(NOTE_CONFLICT)
    if not ("sourced" in main.flags or main.source == "official" or "article_text" in main.flags) and main.source == "import":
        notes.append(NOTE_UNVERIFIED)        # the old data answers only where no approved source does (R10)
    if not d.confident:
        notes.append(NOTE_UNSURE)
    if d.instructed:
        notes.append(NOTE_INSTRUCTED)
    hints = []                      # guidance, not caution: shown in a calmer style
    if reading and reading.personal:
        hints.append(NOTE_PERSONAL)
    if reading and reading.opinion:
        hints.append(NOTE_OPINION)
    if reading and reading.others and d.related and d.kind == "answer":
        hints.append(NOTE_MULTI)
    use_llm = engine.provider is not None and tuning.use_llm and not d.instructed
    fallback = extractive(kb, d.main)
    # speed (R10): a short stored answer is already the answer, and a phrasing that passed the guard for the
    # same question, entry and knowledge-base version is given again without calling the model
    direct = use_llm and len(fallback) <= engine.cfg.direct_max_chars and kb.article_of(d.main) is None \
        and "article_text" not in main.flags
    key = (kb.version, norm(question), d.main, tuning.chat_model) if use_llm and not previous else None
    cached = engine.phrasings.get(key) if key else None
    if direct or cached:
        use_llm = False
        engine.metrics.fallback("direct" if direct else "cached")
    mid = store.add_message(conv_id, "bot", "", kind="answer", system=sysname, kb_ids=[kb.entries[i].id for i in d.sources],
                            model=tuning.chat_model if use_llm else None, **metrics)
    sources = model_sources(kb, d)
    turn = Turn(conv_id, mid, started, question, previous, kb, d, fallback=fallback,
                sources=sources, use_llm=use_llm, cache_key=key)
    view = source_view(kb, d.main)
    out = [sse("meta", {**base, "message_id": mid, "system_index": d.system,
                        "source": kb.public_entry(d.main) | view, "matched": main.question,
                        "elsewhere": kb.systems[d.elsewhere] if d.elsewhere is not None else None,
                        "phrasing": use_llm, "fallback": turn.fallback,
                        "notes": notes, "hints": hints, "related": [kb.public_entry(i) for i in d.related]})]
    if cached:
        turn.text, turn.ok = cached, 1
        out.append(sse("token", {"t": cached}))
    return turn, out


def _chat_turn(engine: Engine, st: State, conv_id: int, question: str, previous: str | None, intent: str,
               ctx_system: int | None, started: float) -> tuple[Turn, list[str]]:
    """A message that is not a question about a regulation: a fixed, approved reply."""
    kb = st.kb
    text = REPLIES[intent]
    options: list[int] = []
    if intent == "emergency":
        # after the urgent instruction, the stored procedures for the same event (an escape, a fire), if any
        ev = EVENT.search(norm(question))
        if ev:
            d = st.dialog.respond(f"ما الإجراءات عند {ev.group(0)}", ctx_system, None)
            pool = ([d.main] + d.related) if d.kind == "answer" else d.options
            root = ev.group(0)[:4]
            options = [i for i in pool if root in norm(kb.entries[i].question)][:3]
    engine.metrics.decision("chat")
    mid = engine.store.add_message(conv_id, "bot", text, kind=f"chat:{intent}", kb_ids=[kb.entries[i].id for i in options],
                                   latency_ms=int((time.time() - started) * 1000))
    turn = Turn(conv_id, mid, started, question, previous, kb, Decision("chat"), done=True)
    return turn, [sse("meta", {"conversation_id": conv_id, "kind": "chat", "intent": intent, "message_id": mid, "text": text,
                               "urgent": intent in ("emergency", "distress"),
                               "options": [kb.public_entry(i) for i in options]}),
                  sse("done", {"message_id": mid})]


def _forms_turn(engine: Engine, st: State, conv_id: int, question: str, previous: str | None, fr: dict,
                started: float) -> tuple[Turn, list[str]]:
    """A request for a form: the matching forms to download, or the departments to choose from."""
    engine.metrics.decision("chat")
    mid = engine.store.add_message(conv_id, "bot", fr["text"], kind="forms", latency_ms=int((time.time() - started) * 1000))
    turn = Turn(conv_id, mid, started, question, previous, st.kb, Decision("chat"), done=True)
    return turn, [sse("meta", {"conversation_id": conv_id, "kind": "forms", "message_id": mid, **fr}),
                  sse("done", {"message_id": mid})]


_STOPS = ".؟?!\n:؛"
SENTENCE_CAP = 160                          # show a long sentence in pieces of about this size


def _sentence_end(text: str, shown: int) -> int:
    """End of the last complete sentence after `shown`, or `shown` when none is complete yet."""
    end = 0
    for i in range(len(text) - 2, shown - 1, -1):   # a stop counts once the next character is a space,
        if text[i] in _STOPS and text[i + 1].isspace():  # so «1.5» is never cut into «1.»
            end = i + 1
            break
    if end > shown:
        return end
    if len(text) - shown >= SENTENCE_CAP:   # no stop yet: release up to the last space
        sp = text.rfind(" ", shown, len(text) - 12)
        return sp + 1 if sp > shown else shown
    return shown


def leaked(text: str) -> bool:
    return any(m in text for m in LEAK_MARKERS)


def stream_safe(text: str, sources: list[dict], question: str) -> bool:
    """The checks that hold for part of an answer: no number the source lacks, no leaked instructions.
    Polarity needs the whole answer (the «لا» may come later) and is checked at the end."""
    if leaked(text):
        return False
    reason = check(text, sources, question)
    return not (reason and reason.startswith("number"))


def chat_generate(engine: Engine, turn: Turn) -> Iterator[str]:
    """Phrase the answer with the model. The caller holds a generation slot for the whole call."""
    engine.metrics.inflight += 1
    text, shown = "", 0                     # shown: how much of the cleaned text the employee has seen
    try:
        for piece in engine.provider.chat_stream(build_messages(turn.question, turn.sources, turn.previous),
                                                 engine.tuning.chat_model):
            if turn.cancel.is_set():
                return                      # leaving the loop closes the model's stream: it stops generating
            text += piece
            if "<think>" in text and "</think>" not in text:
                continue
            clean = clean_output(text)
            cut = _sentence_end(clean, shown)
            if cut <= shown:
                continue
            # a sentence is shown only after it passes: an invented number or leaked instructions never
            # reach the screen, even for a moment, and the source text replaces the whole answer at once
            if not stream_safe(clean[:cut], turn.sources, turn.question):
                log.info("answer stopped mid-stream by the guard (message %s)", turn.mid)
                turn.text, turn.ok = turn.fallback, 0
                engine.metrics.fallback("ungrounded")
                yield sse("replace", {"text": turn.fallback, "note": NOTE_EXTRACTIVE})
                return
            turn.partial = clean[:cut]
            yield sse("token", {"t": clean[shown:cut]})
            shown = cut
        text = clean_output(text)
        ok = grounded(text, turn.sources, turn.question) and NOT_FOUND_PHRASE not in text \
            and not leaked(text)
        if ok and len(text) > shown:
            turn.partial = text
            yield sse("token", {"t": text[shown:]})
        if ok:
            turn.text, turn.ok = text, 1
            if turn.cache_key:
                engine.phrasings.put(turn.cache_key, text)
        else:
            log.info("answer failed grounding check; using source text (message %s)", turn.mid)
            turn.text, turn.ok = turn.fallback, 0
            engine.metrics.fallback("ungrounded")
            yield sse("replace", {"text": turn.fallback, "note": NOTE_EXTRACTIVE})
    except ModelError as exc:
        log.warning("model unavailable: %s", exc)
        turn.text, turn.ok = turn.fallback, None
        engine.metrics.fallback("model_error")
        yield sse("replace", {"text": turn.fallback, "note": NOTE_NO_MODEL})
    finally:
        engine.metrics.inflight -= 1


def chat_busy(engine: Engine, turn: Turn) -> list[str]:
    turn.text, turn.ok = turn.fallback, None
    engine.metrics.fallback("busy")
    return [sse("replace", {"text": turn.fallback, "note": NOTE_BUSY})]


NOTE_STOPPED = "أوقفت الإجابة قبل اكتمالها."


def chat_finish(engine: Engine, turn: Turn) -> list[str]:
    if turn.stopped and not turn.text:
        # what was written stays when it passes the guard; otherwise the stored text, never an empty answer
        part = turn.partial.strip()
        ok = bool(part) and grounded(part, turn.sources or [], turn.question)
        turn.text, turn.ok = (part, None) if ok else (turn.fallback, None)
        engine.metrics.fallback("stopped")
    if not turn.use_llm and not turn.text:
        turn.text = turn.fallback
        out = [sse("replace", {"text": turn.fallback, "note": ""})]
    else:
        out = []
    if not turn.text:                       # the stream was cut before any outcome: never store an empty answer
        turn.text = turn.fallback
    engine.store.update_message_text(turn.mid, turn.text, turn.ok, int((time.time() - turn.started) * 1000))
    engine.metrics.latency(time.time() - turn.started)
    return out + [sse("done", {"message_id": turn.mid})]


QUEUED = "الطلبات كثيرة الآن، سؤالك في الانتظار…"


async def _generate(engine: Engine, turn: Turn):
    """Run the model in a worker thread and relay its events. The thread owns the generation slot and the
    model stream; setting turn.cancel makes it leave at the next piece, which closes the stream and frees
    the slot, so a stopped answer stops costing the model server at once."""
    import asyncio
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    end = object()

    def post(item):
        try:
            loop.call_soon_threadsafe(queue.put_nowait, item)
        except RuntimeError:            # the request's loop is gone: nobody is listening any more
            turn.cancel.set()

    def work():
        try:
            gen = chat_generate(engine, turn)
            try:
                for ev in gen:
                    post(ev)
                    if turn.cancel.is_set():
                        break
            finally:
                gen.close()
        except Exception as exc:  # reported to the async side, which answers with the source text
            post(exc)
        finally:
            engine.slots.release()
            post(end)

    threading.Thread(target=work, name=f"generate-{turn.mid}", daemon=True).start()
    try:
        while True:
            ev = await queue.get()
            if ev is end:
                return
            if isinstance(ev, Exception):
                raise ev
            yield ev
    finally:
        turn.cancel.set()               # harmless after a normal end; stops the worker after a cut


async def chat_async(engine: Engine, user_id: int, question: str, conv_id: int | None,
                     ctx_system: int | None, entry_id: str | None):
    """The web path. Waiting for a generation slot happens on the event loop, so a queue of
    employees waiting for the model never ties up the threads that serve logins and pages.
    When the employee stops the answer (the browser closes the request), the generation stops too and
    the turn is still recorded: what was written, or the stored text."""
    import asyncio

    import anyio
    from starlette.concurrency import run_in_threadpool

    turn, first = await run_in_threadpool(chat_begin, engine, user_id, question, conv_id, ctx_system, entry_id)
    for ev in first:
        yield ev
    if turn.done:
        return
    finished = False
    try:
        if turn.use_llm:
            got = engine.slots.acquire(blocking=False)
            if not got:
                yield sse("status", {"text": QUEUED, "stage": "queued"})
                deadline = time.monotonic() + engine.cfg.queue_wait_seconds
                while not got and time.monotonic() < deadline:
                    await asyncio.sleep(0.1)
                    got = engine.slots.acquire(blocking=False)
            if got:
                try:
                    async for ev in _generate(engine, turn):
                        yield ev
                except Exception:
                    log.exception("answer generation failed (message %s); sending the source text", turn.mid)
                    turn.text, turn.ok = turn.fallback, None
                    yield sse("replace", {"text": turn.fallback, "note": NOTE_NO_MODEL})
            else:
                for ev in chat_busy(engine, turn):
                    yield ev
        out = await run_in_threadpool(chat_finish, engine, turn)
        finished = True
        for ev in out:
            yield ev
    finally:
        if not finished:                # the request was cut: record the turn even while being cancelled
            turn.stopped = True
            turn.cancel.set()
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(chat_finish, engine, turn)


def chat(engine: Engine, user_id: int, question: str, conv_id: int | None,
         ctx_system: int | None, entry_id: str | None) -> Iterator[str]:
    """Synchronous path (command line, evaluation). Same phases, blocking wait for a slot."""
    turn, first = chat_begin(engine, user_id, question, conv_id, ctx_system, entry_id)
    yield from first
    if turn.done:
        return
    if turn.use_llm:
        got = engine.slots.acquire(blocking=False)
        if not got:
            yield sse("status", {"text": QUEUED})
            got = engine.slots.acquire(timeout=engine.cfg.queue_wait_seconds)
        if got:
            try:
                yield from chat_generate(engine, turn)
            finally:
                engine.slots.release()
        else:
            yield from chat_busy(engine, turn)
    yield from chat_finish(engine, turn)


def decide(st: State, question: str, ctx_system: int | None, previous: str | None, entry_id: str | None) -> Decision:
    kb = st.kb
    if entry_id and entry_id in kb.by_id:  # a suggested or related question the user clicked: its entry is known
        idx = kb.by_id[entry_id]
        d = st.dialog.respond(kb.entries[idx].question, kb.entries[idx].system)
        others = [i for i in (d.sources if d.kind == "answer" else []) if i != idx]
        related = [i for i in (d.related if d.kind == "answer" else []) if i != idx]
        return Decision("answer", main=idx, sources=[idx] + others[:3], related=related,
                        system=kb.entries[idx].system, confident=True, used_query=kb.entries[idx].question, cover=1.0)
    if ctx_system is not None and not (0 <= ctx_system < len(kb.systems)):
        ctx_system = None
    return st.dialog.respond(question, ctx_system, previous)
