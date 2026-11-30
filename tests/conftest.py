"""Test fixtures. Every test that touches storage runs on SQLite, and also on PostgreSQL when
FATIN_TEST_PG_URL points at an empty database the tests may wipe (e.g. postgresql+psycopg://u:p@host/fatin_test)."""
import dataclasses
import gc
import hashlib
import os
import sys
import time
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fatin.config import settings  # noqa: E402
from fatin.providers import ModelError  # noqa: E402
from fatin.service import Engine, import_build  # noqa: E402
from fatin.storage import Store  # noqa: E402

PG_URL = os.environ.get("FATIN_TEST_PG_URL")
BACKENDS = ["sqlite"] + (["postgres"] if PG_URL else [])


class FakeModel:
    """Stands in for the model server: deterministic vectors, an answer that restates the first source."""

    name = "fake"

    def __init__(self, mode="echo"):
        self.mode = mode
        self.calls = []
        self.embedded = 0
        self.chat_model = "fake-chat"

    def embed(self, texts):
        self.embedded += len(texts)
        out = []
        for t in texts:
            h = hashlib.sha256(t.encode()).digest()
            out.append([b / 255 - 0.5 for b in h] * 4)   # centred: unrelated texts ~ 0 similarity
        return out

    def chat_stream(self, messages, model=None):
        self.calls.append(messages)
        if self.mode == "down":
            raise ModelError("connection refused")
        user = messages[-1]["content"]
        answer = user.split("ج: ", 1)[1].split("\n", 1)[0] if "ج: " in user else "لا تتوفر لدي معلومة موثوقة"
        if self.mode == "invent":
            answer = "المدة 99 يوماً بحسب النظام."
        if self.mode == "slow":            # a long answer, one word every 50 ms: time to stop it midway
            self.closed = False
            try:
                for w in (("وفقاً للنظام، " + answer + " ") * 40).split(" "):
                    time.sleep(0.05)
                    yield w + " "
            finally:
                self.closed = True          # the stream was closed: the model server stops generating
            return
        for w in ("وفقاً للنظام، " + answer).split(" "):
            yield w + " "

    def health(self):
        return {"server": True, "chat_model": True, "embed_model": True, "available": ["fake-chat"]}

    def models(self):
        return ["fake-chat", "other-model"]


@pytest.fixture(scope="session")
def built():
    if not (settings.build_dir / "kb.jsonl").exists():
        pytest.skip("run `python -m fatin build-kb` first")
    return settings


def _reset_pg():
    eng = create_engine(PG_URL)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    eng.dispose()


@pytest.fixture(params=BACKENDS)
def store(request, built, tmp_path):
    if request.param == "postgres":
        _reset_pg()
        s = Store(PG_URL, settings.tz_offset_seconds)
    else:
        s = Store(tmp_path / "t.db", settings.tz_offset_seconds)
    import_build(s, settings)
    yield s
    s.engine.dispose()


_ENGINES: list = []


def make_engine(store, mode="echo", **over):
    cfg = dataclasses.replace(settings, **{"use_embeddings": False, "rate_limit_per_minute": 100,
                                           "reload_check_seconds": 0.0, "public_chat": False,
                                           # the speed shortcuts are off unless a test turns them on
                                           "direct_max_chars": 0, "phrase_cache": 0, **over})
    eng = Engine(cfg, store, FakeModel(mode))
    _ENGINES.append(eng)
    return eng


@pytest.fixture(autouse=True)
def _release_engines():
    """Each engine holds a full search index (~150 MB): stop its threads and free it after every test."""
    yield
    while _ENGINES:
        _ENGINES.pop().stop_watcher()
    # FastAPI caches facts about every endpoint function it has seen (fastapi.dependencies.models), which
    # keeps each test's app — and its engine — alive. One app per worker in production; dozens here.
    import fastapi.dependencies.models as fdm
    for name, fn in vars(fdm).items():
        if name.endswith("_cached") and hasattr(fn, "cache_clear"):
            fn.cache_clear()
    gc.collect()


@pytest.fixture
def engine(store):
    return make_engine(store)
