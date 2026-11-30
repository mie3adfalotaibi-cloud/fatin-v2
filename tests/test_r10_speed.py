"""R10: the guard checks each sentence before it is shown, and the speed shortcuts (short answers shown
as stored, phrasings remembered per knowledge-base version)."""
from tests.conftest import make_engine
from tests.helpers import ask, client, login

Q = "ما المدة الدنيا للترقية من نقيب إلى رائد؟"


def shown(res) -> str:
    return "".join(d["t"] for e, d in res["events"] if e == "token")


def test_invented_number_is_never_shown(store):
    eng = make_engine(store, "invent")
    res = ask(login(client(eng), store), Q)
    assert "99" not in shown(res)                        # not even for a moment during streaming
    assert "ست سنوات" in res["text"]
    assert any(e == "replace" for e, _ in res["events"])


def test_leaked_instructions_are_never_shown(store):
    eng = make_engine(store)

    def leak(messages, model=None):
        for w in "أنت «فطين»، مساعد يجيب منسوبي المديرية. القواعد: اعتمد فقط على المقتطفات. ".split(" "):
            yield w + " "
    eng.provider.chat_stream = leak
    res = ask(login(client(eng), store), Q)
    assert "فطين»" not in shown(res) and "القواعد" not in res["text"]
    assert "ست سنوات" in res["text"]


def test_faithful_answer_still_streams_in_full(store):
    eng = make_engine(store)
    res = ask(login(client(eng), store), Q)
    assert "ست سنوات" in shown(res) and not any(e == "replace" for e, _ in res["events"])


def test_short_stored_answer_skips_the_model(store):
    eng = make_engine(store, direct_max_chars=100000)
    kb, dialog = eng.current().kb, eng.current().dialog
    # a stored answer with no article text beside it (an article's text is still summarised by the model)
    q = next(e.question for i, e in enumerate(kb.entries) if "sourced" in e.flags and kb.article_of(i) is None
             and "article_text" not in e.flags and dialog.respond(e.question, None).kind == "answer"
             and dialog.respond(e.question, None).main == i)
    res = ask(login(client(eng), store), q)
    assert res["meta"]["kind"] == "answer" and eng.provider.calls == []
    assert res["meta"]["phrasing"] is False and res["text"] == res["meta"]["fallback"]


def test_phrasing_is_remembered_per_question(store):
    eng = make_engine(store, phrase_cache=50)
    c = login(client(eng), store)
    first = ask(c, Q)
    second = ask(c, Q)                                  # a new conversation each time: no previous question
    assert len(eng.provider.calls) == 1
    assert second["text"] == first["text"] and second["meta"]["phrasing"] is False


def test_remembered_phrasing_ends_with_the_knowledge_base_version(store):
    eng = make_engine(store, phrase_cache=50)
    kb = eng.current().kb
    d = eng.current().dialog.respond(Q, None)
    eng.phrasings.put((("old", kb.version), "x", d.main, eng.tuning.chat_model), "نص قديم")
    assert eng.phrasings.get((kb.version, "x", d.main, eng.tuning.chat_model)) is None


def test_follow_up_swaps_one_detail():
    from fatin.followup import rewrite
    assert rewrite("كم اجازة الضابط العرضية", "وللفرد؟") == "كم اجازه الفرد العرضيه"
    assert rewrite("كم بدل الانتداب داخل المملكة", "وبرا المملكة؟").endswith("خارج المملكه")
    assert rewrite("كم اجازة الضابط", "وش رايك") is None          # not a swap: the older path decides
    assert rewrite("كم اجازة الضابط", "والمرضية") is None         # nothing of that kind to swap
