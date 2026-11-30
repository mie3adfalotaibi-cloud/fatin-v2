"""Turning a stored entry into an answer an employee can read on its own.

Many stored answers only make sense next to their question («نعم.», «لا، بقرار جديد.»). Shown alone
they say nothing, so a yes/no answer is rewritten as a full sentence from its own question; nothing
is added that the entry does not already state.
"""
import re

_YES = re.compile(r"^\s*نعم\s*[،,.:؛]?\s*")
_NO = re.compile(r"^\s*(?:لا|كلا)\s*[،,.:؛]\s*|^\s*(?:لا|كلا)\s*$")
_ASK = re.compile(r"^\s*(?:و?هل)\s+")
_END = re.compile(r"[\s؟?.!،]+$")
# the employee asked in the first person; Fatin answers in the second
_PERSON = [(re.compile(r"(?<!\S)لي(?!\S)"), "لك"), (re.compile(r"(?<!\S)عليّ?(?!\S)"), "عليك"),
           (re.compile(r"(?<!\S)أنا(?!\S)"), "أنت"), (re.compile(r"(?<!\S)راتبي(?!\S)"), "راتبك")]
_VERB = re.compile(r"^[يت]")


def _second_person(s: str) -> str:
    for rx, rep in _PERSON:
        s = rx.sub(rep, s)
    return s


def self_contained(question: str, answer: str) -> str:
    """«هل يخضع الضابط للقيود أثناء الاستيداع؟» + «نعم.» → «نعم، يخضع الضابط للقيود أثناء الاستيداع.»"""
    a = answer.strip()
    if not _ASK.match(question):
        return a
    rest = _second_person(_END.sub("", _ASK.sub("", question.strip(), count=1)))
    if not rest:
        return a
    yes, no = _YES.match(a), _NO.match(a)
    tail = _END.sub("", a[(yes or no).end():]) if (yes or no) else ""
    if tail and len(tail.split()) > 6:
        return a                                     # the answer already says it in full
    tail = f"، {tail}" if tail else ""
    if yes:
        return f"نعم، {rest}{tail}."
    if no:
        if _VERB.match(rest):
            return f"لا، لا {rest}{tail}."
        return f"لا{tail}. (جواباً عن: {question.strip()})"
    return a
