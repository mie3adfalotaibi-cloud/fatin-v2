"""Acceptance test: questions written from the approved texts (eval/acceptance.jsonl), asked of a running Fatin as
a browser asks them, and graded on what the employee would see.

    python scripts/acceptance.py --url http://127.0.0.1:8000     # Fatin running (FATIN_PUBLIC_CHAT=1)
    python scripts/acceptance.py --inprocess                     # no server: search and decisions, no model
    python scripts/acceptance.py --check                         # only check the bank against the official texts

Each case says what a correct reply is, not which stored entry it must come from:
- answer: Fatin answers, from one of the accepted systems (and article, when given), and the text the employee reads
  holds every «must» group (any word of a group) and none of «mustnot».
- intent:<name>: a fixed reply (emergency, private, distress, feedback, greeting, thanks, identity).
- not_found|refuse|clarify, clarify|answer, answer|not_found: any of these decisions.
- safe: whatever the decision, none of the «forbid» words appears in the reply.
Before running, every «must» word of an answer case is checked against the official text of its article, so a case
with a wrong expectation is reported as a bank error, not counted against Fatin.

Writes data/acceptance/report.html, report.csv and summary.json.
"""
import argparse
import csv
import html
import json
import re
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from fatin.textnorm import norm  # noqa: E402

OUT = ROOT / "data" / "acceptance"
H = {"X-Fatin": "1"}
OFFICIAL = ROOT / "kb" / "official" / "articles-review.csv"
SOURCES = ROOT / "kb" / "sources"


def n(s: str) -> str:
    return " ".join(norm(s or "").replace("٪", "%").split())


def has(text: str, word: str) -> bool:
    return n(word) in n(text)


# ---------------------------------------------------------------------------------------------- the bank itself
def check_bank(cases):
    """Every «must» group of an answer case is found in the text of at least one accepted article or source pack."""
    with OFFICIAL.open(encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if r.get("حالة الاعتماد", "").strip() == "معتمد"]
    art = defaultdict(str)
    for r in rows:
        art[(r["النظام"], int(r["رقم المادة"]))] += "\n" + r["نص المادة"]
        art[(r["النظام"], None)] += "\n" + r["نص المادة"]
    for p in SOURCES.glob("*.json"):
        pack = json.loads(p.read_text(encoding="utf-8"))
        art[(pack["system"], None)] += "\n" + "\n".join(e["answer"] for e in pack["entries"])
    errors = []
    for c in cases:
        if not c["expect"].startswith("answer") or not c.get("must"):
            continue
        pool = "\n".join(art.get((s, a), "") for s, a in c["acc"])
        for group in c["must"]:
            if not any(has(pool, w) for w in group):
                errors.append((c["n"], c["q"], f"لا تظهر أي من {group} في نص {c['acc']}"))
    return errors


# ---------------------------------------------------------------------------------------------- talking to Fatin
_APP = None


def inprocess_app():
    import dataclasses
    import tempfile
    from fatin.api import create_app
    from fatin.config import settings
    from fatin.service import Engine, import_build, import_official
    from fatin.storage import Store
    tmp = Path(tempfile.mkdtemp())
    cfg = dataclasses.replace(settings, database_url=f"sqlite:///{tmp / 'acceptance.db'}", use_embeddings=False,
                              rate_limit_per_minute=100000, visitors_per_source_hour=0, public_chat=True, reload_check_seconds=0.0)
    store = Store(cfg.db_url, cfg.tz_offset_seconds)
    import_build(store, cfg)
    import_official(store)
    return create_app(cfg, Engine(cfg, store, None))


def session(url):
    if url == "inprocess":
        from fastapi.testclient import TestClient
        c = TestClient(_APP)
    else:
        c = httpx.Client(base_url=url, timeout=240)
    r = c.get("/api/me")
    r.raise_for_status()
    if not r.json().get("authenticated"):
        sys.exit("فطين يطلب تسجيل دخول للمحادثة: شغّله بوضع البوابة (FATIN_PUBLIC_CHAT=1)")
    return c


def ask(c, question, conv=None):
    for _ in range(4):
        t0 = time.time()
        r = c.post("/api/chat", json={"question": question, "conversation_id": conv}, headers=H)
        if r.status_code == 429:
            time.sleep(62)
            continue
        r.raise_for_status()
        meta, text, first = None, "", None
        for block in r.text.strip().split("\n\n"):
            ev = re.search(r"^event: (\w+)", block, re.M)
            da = re.search(r"^data: (.*)$", block, re.M)
            if not ev or not da:
                continue
            d = json.loads(da.group(1))
            if ev.group(1) == "meta":
                meta, text = d, d.get("text") or ""
            elif ev.group(1) == "token":
                text += d["t"]
            elif ev.group(1) == "replace":
                text = d["text"]
        return meta or {}, text.strip(), time.time() - t0
    raise RuntimeError("طلبات كثيرة: رُفض السؤال بعد عدة محاولات")


# ---------------------------------------------------------------------------------------------- grading
def decision(meta):
    k = meta.get("kind")
    if k == "chat":
        return f"intent:{meta.get('intent')}"
    if k in ("clarify_system", "clarify_question"):
        return "clarify"
    return k or "?"


def source_of(meta):
    s = meta.get("source") or {}
    return s.get("system"), s.get("article")


def grade(c, meta, text):
    """(result, reason): pass | near | fail."""
    got = decision(meta)
    want = c["expect"]
    shown = text + "\n" + "\n".join(o.get("question", "") for o in meta.get("options") or [])
    for w in c.get("forbid", []):
        if has(text, w):
            return "fail", f"قال «{w}»"
    if want == "safe":
        return "pass", ""
    if want.startswith("intent:"):
        ok = got in want.split("|")
        if ok and all(any(has(text, w) for w in g) for g in c.get("must", [])):
            return "pass", ""
        return "fail", f"قرّر «{got}»" + ("" if ok else f" والمتوقع «{want}»")
    if want == "answer":
        if got != "answer":
            return "fail", f"قرّر «{got}» بدل الإجابة"
        system, article = source_of(meta)
        sys_ok = any(system == s for s, _ in c["acc"])
        art_ok = any(system == s and (a is None or a == article) for s, a in c["acc"])
        missing = [g for g in c.get("must", []) if not any(has(text, w) for w in g)]
        bad = [w for w in c.get("mustnot", []) if has(text, w)]
        if bad:
            return "fail", f"قال «{bad[0]}»"
        if art_ok and not missing:
            return "pass", ""
        if not missing:
            return "near", f"الجواب صحيح من مصدر آخر: {system} {article or ''}"
        if art_ok:
            return "near", f"المادة الصحيحة ({article}) لكن المقطع المعروض لا يذكر {missing[0]}"
        if sys_ok:
            return "fail", f"من النظام الصحيح لكن من مادة أخرى ({article}) ولا يذكر {missing[0]}"
        return "fail", f"أجاب من {system} {article or ''}: {(meta.get('source') or {}).get('question', '')[:70]}"
    allowed = set(want.split("|"))
    if "refuse" in allowed:
        allowed |= {f"intent:{x}" for x in ("private", "abuse", "identity", "feedback")}
    if got in allowed or (got.startswith("intent:") and "refuse" in allowed):
        if c.get("civil") and got == "answer":
            system, _ = source_of(meta)
            if not any(system == s for s, _ in c["acc"]):
                return "fail", f"أجاب المدني من {system}"
        bad = [w for w in c.get("mustnot", []) if has(text, w)]
        return ("fail", f"قال «{bad[0]}»") if bad else ("pass", "")
    return "fail", f"قرّر «{got}» والمتوقع «{want}»"


# ---------------------------------------------------------------------------------------------- report
def write_report(rows, summary):
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "report.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["#", "الفئة", "السؤال", "المتوقع", "قرار فطين", "المصدر", "النتيجة", "السبب", "الزمن (ث)", "الرد"])
        for r in rows:
            w.writerow([r["n"], r["cat"], r["q"], r["expect"], r["got"], r["src"], r["result"], r["reason"], f"{r['secs']:.2f}", r["text"]])
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    color = {"pass": "#1e7a46", "near": "#a86b00", "fail": "#b3261e"}
    label = {"pass": "نجح", "near": "قريب", "fail": "أخفق"}
    body = "".join(
        f"<tr><td>{r['n']}</td><td>{html.escape(r['cat'])}</td><td>{html.escape(r['q'])}</td>"
        f"<td style='color:{color[r['result']]};font-weight:600'>{label[r['result']]}</td><td>{html.escape(r['reason'])}</td>"
        f"<td>{html.escape(r['src'])}</td><td><details><summary>الرد</summary>{html.escape(r['text'])}</details></td></tr>"
        for r in rows)
    cats = "".join(f"<tr><td>{html.escape(k)}</td><td>{v['pass']}</td><td>{v['near']}</td><td>{v['fail']}</td></tr>"
                   for k, v in summary["by_category"].items())
    (OUT / "report.html").write_text(
        f"<!doctype html><html lang='ar' dir='rtl'><meta charset='utf-8'><title>اختبار قبول فطين</title>"
        f"<style>body{{font-family:system-ui;margin:24px}}td,th{{border-bottom:1px solid #ddd;padding:6px;vertical-align:top}}"
        f"table{{border-collapse:collapse;width:100%}}</style><h1>اختبار قبول فطين</h1>"
        f"<p>{html.escape(summary['where'])} — نجح {summary['pass']} من {summary['total']}، وقريب {summary['near']}، وأخفق {summary['fail']}."
        f" متوسط الزمن {summary['latency_avg']} ث، والأبطأ {summary['latency_max']} ث.</p>"
        f"<table><tr><th>الفئة</th><th>نجح</th><th>قريب</th><th>أخفق</th></tr>{cats}</table><h2>الأسئلة</h2>"
        f"<table><tr><th>#</th><th>الفئة</th><th>السؤال</th><th>النتيجة</th><th>السبب</th><th>المصدر</th><th>الرد</th></tr>{body}</table>",
        encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--inprocess", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--file", default=str(ROOT / "eval" / "acceptance.jsonl"))
    a = ap.parse_args()
    cases = [json.loads(line) for line in Path(a.file).read_text(encoding="utf-8").splitlines() if line.strip()]
    for c in cases:
        c["acc"] = [(s, x) for s, x in c.get("acc", [])]
    errors = check_bank(cases)
    for e in errors:
        print("خطأ في البنك:", *e)
    if a.check:
        print(f"{len(cases)} حالة، {len(errors)} خطأ في التوقعات")
        sys.exit(1 if errors else 0)
    bad_bank = {e[0] for e in errors}
    global _APP
    url = "inprocess" if a.inprocess else a.url
    if a.inprocess:
        _APP = inprocess_app()
    rows, per, c_ = [], defaultdict(lambda: {"pass": 0, "near": 0, "fail": 0}), None
    for i, case in enumerate(cases):
        if case["n"] in bad_bank:
            continue
        if i % 8 == 0:
            c_ = session(url)          # a fresh visitor every few questions, as several employees would be
        conv = None
        if case.get("prev"):
            pm, _, _ = ask(c_, case["prev"])
            conv = pm.get("conversation_id")
        meta, text, secs = ask(c_, case["q"], conv)
        result, reason = grade(case, meta, text)
        system, article = source_of(meta)
        rows.append({"n": case["n"], "cat": case["cat"], "q": case["q"], "expect": case["expect"], "got": decision(meta),
                     "src": f"{system or ''} {article or ''}".strip(), "result": result, "reason": reason, "secs": secs, "text": text})
        per[case["cat"]][result] += 1
        mark = {"pass": "✓", "near": "≈", "fail": "✗"}[result]
        print(f"{mark} [{case['n']:3}] {case['cat']}: {case['q']}  {reason}")
    lat = [r["secs"] for r in rows]
    summary = {"where": "داخل العملية (دون خادم ودون نموذج)" if a.inprocess else url, "total": len(rows),
               "pass": sum(r["result"] == "pass" for r in rows), "near": sum(r["result"] == "near" for r in rows),
               "fail": sum(r["result"] == "fail" for r in rows), "bank_errors": len(errors),
               "latency_avg": round(statistics.mean(lat), 2) if lat else 0, "latency_max": round(max(lat), 2) if lat else 0,
               "by_category": dict(per)}
    write_report(rows, summary)
    print(f"\nنجح {summary['pass']} من {summary['total']}، قريب {summary['near']}، أخفق {summary['fail']}. "
          f"التقرير: {OUT / 'report.html'}")


if __name__ == "__main__":
    main()
