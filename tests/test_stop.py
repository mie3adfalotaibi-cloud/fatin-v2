"""Stopping an answer: the browser closes the request, and the model stops, the slot is freed and the turn
is still recorded — what was written when it passes the guard, otherwise the stored text."""
import asyncio
import json
import time

from fatin.service import chat_async
from tests.conftest import make_engine

Q = "ما المدة الدنيا للترقية من نقيب إلى رائد؟"


def _events(chunks):
    out = []
    for c in chunks:
        for block in c.strip().split("\n\n"):
            lines = dict(l.split(": ", 1) for l in block.split("\n") if ": " in l)
            out.append((lines["event"], json.loads(lines["data"])))
    return out


def test_stopping_frees_the_slot_closes_the_stream_and_records_the_turn(store):
    eng = make_engine(store, mode="slow", max_concurrent_generations=1)
    uid = store.create_user("emp1", "emp1", "Strong-pass-123", "user")
    seen = []

    async def ask_and_stop():
        agen = chat_async(eng, uid, Q, None, None, None)

        async def consume():
            async for chunk in agen:
                seen.append(chunk)

        task = asyncio.create_task(consume())
        while not any("event: token" in c for c in seen):
            await asyncio.sleep(0.02)
        task.cancel()                       # what the web server does when the browser closes the request
        try:
            await task
        except asyncio.CancelledError:
            pass

    started = time.time()
    asyncio.run(ask_and_stop())
    meta = next(d for e, d in _events(seen) if e == "meta")
    assert meta["phrasing"] is True and meta["fallback"]
    for _ in range(40):                     # the worker leaves at its next piece (50 ms)
        if eng.slots._value == 1 and eng.provider.closed:
            break
        time.sleep(0.05)
    assert eng.slots._value == 1, "the generation slot must be free again"
    assert eng.provider.closed, "the model stream must be closed"
    assert time.time() - started < 5, "the long answer must not run to its end"
    msg = store.conversation(meta["conversation_id"])["messages"][-1]
    assert msg["role"] == "bot" and msg["text"].strip() and msg["grounded"] is None


def test_a_new_question_after_stopping_is_answered(store):
    eng = make_engine(store, mode="slow", max_concurrent_generations=1)
    uid = store.create_user("emp2", "emp2", "Strong-pass-123", "user")

    async def run():
        first = chat_async(eng, uid, Q, None, None, None)
        got = []
        async for chunk in first:
            got.append(chunk)
            if "event: token" in chunk:
                break
        await first.aclose()                # stopped by a new question from the same employee
        eng.provider.mode = "echo"
        second = [c async for c in chat_async(eng, uid, "هل يجوز للفرد تقديم طلب استقالة؟", None, None, None)]
        return second

    second = _events(asyncio.run(run()))
    assert [e for e, _ in second][-1] == "done"
    assert eng.slots._value == 1
