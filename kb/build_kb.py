"""Build Fatin's knowledge base from the raw Q&A export.

    python kb/build_kb.py data/raw/chat_data.jsonl data/build [data/review/decisions.csv]

The optional decisions file is review.csv after a subject-matter expert filled the decision
column: اعتماد (approve as is), تعديل (replace the answer), حذف (remove the entry).

Writes:
    kb.jsonl          cleaned, de-duplicated entries (one per line)
    systems.json      the 12 systems with counts and 5 suggested questions each
    review.csv        entries a subject-matter expert must confirm (UTF-8 for Excel)
    report.json       before/after statistics for the phase-gate evidence
"""
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

DIAC = re.compile(r"[ً-ْـ]")

# Lam-alef ligatures broken by PDF text extraction ("واإلداري" -> "والإداري").
PDF_FIXES = [
    ("الالئحة", "اللائحة"), ("الئحة", "لائحة"), ("اإل", "الإ"), ("األ", "الأ"), ("اآل", "الآ"),
    ("االج", "الاج"), ("االت", "الات"), ("االس", "الاس"), ("االن", "الان"), ("االح", "الاح"),
    ("لإلطالع", "للاطلاع"), ("نآمل", "نأمل"), ("ألحكام", "لأحكام"), ("إلصدار", "لإصدار"), ("املطلوب", "المطلوب"), ("جيب ان", "يجب أن"),
]
PDF_SUSPECT = re.compile(r"(اإل|األ|الئ|اال[جتسنح])")

HEDGE = re.compile(r"(لم تنص|لم ينص|غالب|ربما|قد يُ|قد ي[^ك]|حسب الحاجة|عادةً)")
COMMENTARY = re.compile(r"(الدرس المستفاد|ما الحكمة|ما الفائدة من هذه المادة)")
PLACEHOLDER = re.compile(r"(إجابات افتراضية|سيتم إضافتها)")
VAGUE_Q = re.compile(r"(هذه المادة|هذا النظام|هذه الحالة|المذكور|\bله\b|\bلها\b|\bعليه\b|أحد الأعضاء)")
# a generated wrapper around a question that was already a question
TEMPLATE_LEAD = re.compile(r"^(?:ما المقصود بـ?|حاب أعرف عن|اشرح لي|وضح لي|وضّح لي)\s+(?=(?:ماهي|ماهو|ما هي|ما هو|ما|من|كم|هل|كيف|متى|لماذا)\s)")
ARTICLE = re.compile(r"المادة\s*(?:رقم\s*)?\(?\s*(\d+)\s*\)?")
# «ما هي المادة 99؟», «ما نص المادة رقم (12)؟»: the answer to such a question is the article itself
ARTICLE_Q = re.compile(r"^(?:ما|ماهي|ما هي|ما هو|ماهو|ما نص|اذكر|اذكر لي|وضح|ما مضمون|ماذا تنص)\s*(?:نص\s*)?"
                       r"(?:ال)?ماد[ةه]\s*(?:رقم\s*)?\(?\s*\d+\s*\)?\s*[؟?.]?\s*$")


def clean_space(s):
    return " ".join(str(s).replace("\xa0", " ").split())


def fix_pdf(s):
    for bad, good in PDF_FIXES:
        s = s.replace(bad, good)
    return s


def clean_question(q):
    q = clean_space(q)
    q = re.sub(r"^\d+\s*[\.\-\)]\s*", "", q)            # "7. كيف ..." -> "كيف ..."
    q = re.sub(r"\s*\(\d+\)\s*(?=؟|\?|$)", "", q)        # "... (3)؟" -> "...؟"
    q = TEMPLATE_LEAD.sub("", q)                              # "ما المقصود بـ ماهي X؟" -> "ماهي X؟"
    return fix_pdf(q)


def key(s):
    s = DIAC.sub("", s)
    s = re.sub("[إأآٱ]", "ا", s).replace("ة", "ه").replace("ى", "ي")
    s = re.sub(r"[^\w\s]", " ", s)
    return " ".join(s.split())


def load_decisions(path):
    if not path or not Path(path).exists():
        return {}
    out = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            d = (row.get("القرار (اعتماد/تعديل/حذف)") or "").strip()
            if d:
                out[(clean_space(row["النظام"]), key(row["السؤال"]), key(row["الإجابة"]))] = (d, clean_space(row.get("الإجابة المعدلة") or ""))
    return out


def build(src, out, decisions_path=None):
    out.mkdir(parents=True, exist_ok=True)
    raw = [json.loads(l) for l in open(src, encoding="utf-8") if l.strip()]
    stats = Counter(raw_rows=len(raw))

    merged = {}
    for n, r in enumerate(raw, 1):
        q_raw, a_raw = r["messages"][0]["content"], r["messages"][-1]["content"]
        system, topic = clean_space(r["category"]), clean_space(r.get("subcategory", ""))
        q, a = clean_question(q_raw), fix_pdf(clean_space(a_raw))
        stats["pdf_fixed"] += (q != clean_space(q_raw) and PDF_SUSPECT.search(q_raw) is not None) or a != clean_space(a_raw)
        if PLACEHOLDER.search(a):
            stats["dropped_placeholder"] += 1
            continue
        k = (system, key(q), key(a))
        if k in merged:
            merged[k]["source_rows"].append(n)
            stats["merged_duplicates"] += 1
            continue
        m = ARTICLE.search(topic) or ARTICLE.search(q)
        flags = []
        if HEDGE.search(a):
            flags.append("unstated")
        if COMMENTARY.search(q):
            flags.append("commentary")
        if len(a) < 15:
            flags.append("short_answer")
        if VAGUE_Q.search(q) and not m:
            flags.append("vague_question")
        if PDF_SUSPECT.search(q + a):
            flags.append("text_artifact")
        merged[k] = {
            "system": system, "topic": topic, "article": int(m.group(1)) if m else None,
            "question": q, "answer": a, "flags": flags, "source_rows": [n],
        }

    entries = merge_paraphrases(list(merged.values()), stats)
    decisions = load_decisions(decisions_path)
    kept = []
    for e in entries:
        d = decisions.get((e["system"], key(e["question"]), key(e["answer"])))
        if d is None:
            kept.append(e)
            continue
        verdict, edited = d
        stats["review_applied"] += 1
        if verdict.startswith("حذف"):
            stats["review_deleted"] += 1
            continue
        if verdict.startswith("تعديل") and edited:
            e["answer"] = edited
        e["flags"] = [f for f in e["flags"] if f not in ("conflict", "unstated", "text_artifact")]
        e["reviewed"] = True
        kept.append(e)
    entries = kept
    descriptions = {}
    for pack, items in source_packs(SOURCES):
        descriptions[pack["system"]] = pack.get("description", "")
        entries += items
        stats["source_entries"] += len(items)
    # old entries of a system no approved source document covers stay, marked so editors can find them
    for e in entries:
        if e["system"] in NO_SOURCE and "sourced" not in e["flags"]:
            e["flags"].append("unsourced")
    # Same question, different answer inside one system -> conflict for human review.
    by_q = defaultdict(list)
    for e in entries:
        by_q[(e["system"], key(e["question"]))].append(e)
    conflict_groups = 0
    for group in by_q.values():
        if len({key(e["answer"]) for e in group}) > 1 and not all(e.get("reviewed") for e in group):
            conflict_groups += 1
            for e in group:
                e["flags"].append("conflict")
            # an approved source answers the same question differently: the source answers, the old entry stays for
            # review («superseded»), and the employees' wordings it gathered now find the source
            sourced = [e for e in group if "sourced" in e["flags"]]
            if sourced:
                src = sourced[0]
                for e in group:
                    if "sourced" in e["flags"]:
                        continue
                    e["flags"].append("superseded")
                    stats["superseded"] += 1
                    for v in e.get("variants", []):
                        if key(v) not in {key(x) for x in [src["question"], *src["variants"]]}:
                            src["variants"].append(v)

    mark_article_texts(entries, stats)
    for e in entries:
        # stable id: the same system/question/answer keeps its id across rebuilds (ratings refer to it)
        e["id"] = "KB-" + hashlib.sha256(f"{e['system']}|{key(e['question'])}|{key(e['answer'])}".encode()).hexdigest()[:8]
        # What the search index sees: system + article give orphan questions their context.
        ctx = f"المادة {e['article']}" if e["article"] else e["topic"]
        alt = " | ".join(e.get("variants", []))
        e["index_text"] = f"{e['system']} | {ctx} | {e['question']} | {e['answer']}" + (f" | {alt}" if alt else "")

    with open(out / "kb.jsonl", "w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps({k: e[k] for k in ("id", "system", "topic", "article", "question", "answer", "flags", "source_rows", "index_text")}
                               | {"variants": e.get("variants", [])}, ensure_ascii=False) + "\n")

    review_flags = {"conflict", "unstated", "text_artifact"}
    with open(out / "review.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["id", "النظام", "السبب", "السؤال", "الإجابة", "القرار (اعتماد/تعديل/حذف)", "الإجابة المعدلة", "المراجع"])
        for e in sorted(entries, key=lambda e: (e["system"], e["question"])):
            hit = [fl for fl in e["flags"] if fl in review_flags]
            if hit:
                w.writerow([e["id"], e["system"], "، ".join(hit), e["question"], e["answer"], "", "", ""])

    systems = build_systems(entries)
    for sy in systems:
        if descriptions.get(sy["name"]):
            sy["description"] = descriptions[sy["name"]]
    json.dump(systems, open(out / "systems.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    flag_counts = Counter(fl for e in entries for fl in e["flags"])
    report = {
        **stats, "kb_entries": len(entries), "systems": len(systems), "conflict_groups": conflict_groups,
        "flags": dict(flag_counts),
        "needs_review": sum(1 for e in entries if set(e["flags"]) & review_flags),
    }
    json.dump(report, open(out / "report.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return report


def _tri(s):
    k = " " + key(s) + " "
    return Counter(k[i:i + 3] for i in range(len(k) - 2))


def _cos(a, b):
    num = sum(v * b.get(t, 0) for t, v in a.items())
    den = (sum(v * v for v in a.values()) * sum(v * v for v in b.values())) ** 0.5
    return num / den if den else 0.0


def merge_paraphrases(entries, stats):
    """The same answer to the same question asked in other words becomes one entry with variants.
    Short answers («نعم.», «الوزير.») are shared by unrelated questions and are never merged."""
    groups = defaultdict(list)
    for e in entries:
        groups[(e["system"], key(e["answer"]))].append(e)
    out = []
    for e in entries:
        group = groups[(e["system"], key(e["answer"]))]
        if len(e["answer"].split()) < 4 or len(group) == 1:
            out.append(e)
            continue
        base = group[0]
        if e is base:
            out.append(e)
            continue
        if _cos(_tri(base["question"]), _tri(e["question"])) >= 0.35 and e["article"] == base["article"]:
            base.setdefault("variants", []).append(e["question"])
            base["source_rows"] += e["source_rows"]
            stats["merged_paraphrases"] += 1
        else:
            out.append(e)
    return out


def mark_article_texts(entries, stats):
    """Flag the entry holding an article's own text (the longest answer to «ما هي المادة N؟»)."""
    best = {}
    for e in entries:
        if e["article"] and ARTICLE_Q.match(e["question"].strip()):
            k = (e["system"], e["article"])
            if k not in best or len(e["answer"]) > len(best[k]["answer"]):
                best[k] = e
    for e in best.values():
        e["flags"].append("article_text")
    stats["article_texts"] = len(best)
    stats["articles"] = len({(e["system"], e["article"]) for e in entries if e["article"]})


# a starter question must make sense on the welcome screen, with no system or article around it
STARTER_VAGUE = re.compile(r"(المادة|النظام|النص|اللائحة|هذه|هذا|ذلك|المذكور|السابق)")
SUGGEST_BAD = {"unstated", "commentary", "short_answer", "vague_question", "text_artifact", "conflict", "superseded"}


def build_systems(entries):
    """Pick 5 clear, self-contained, varied questions per system as starter suggestions."""
    groups = defaultdict(list)
    for e in entries:
        groups[e["system"]].append(e)
    pinned = json.loads(PINNED.read_text(encoding="utf-8")) if PINNED.exists() else {}
    systems = []
    for name, items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        chosen = [e for q in pinned.get(name, []) for e in items if e["question"] == q][:5]
        pool = sorted(
            (e for e in items if not set(e["flags"]) & SUGGEST_BAD and 12 <= len(e["question"]) <= 70
             and 25 <= len(e["answer"]) <= 400 and e not in chosen and not STARTER_VAGUE.search(e["question"])
             and len(e["question"].split()) >= 4),
            key=lambda e: (len(e["question"]), e["id"]),
        )
        seen_topics = {e["topic"] for e in chosen}
        for e in pool:  # first pass: one per topic for variety
            if len(chosen) == 5:
                break
            if e["topic"] not in seen_topics:
                chosen.append(e)
                seen_topics.add(e["topic"])
        for e in pool:
            if len(chosen) == 5:
                break
            if e not in chosen:
                chosen.append(e)
        systems.append({
            "name": name, "entries": len(items),
            "suggested": [{"id": e["id"], "question": e["question"]} for e in chosen],
        })
    return systems


PINNED = Path(__file__).with_name("pinned_suggestions.json")
# systems with no approved source document (docs/sources.md); their entries are flagged «unsourced»
NO_SOURCE = {"نظام نزيل", "لائحة الشرطة العسكرية"}
SOURCES = Path(__file__).with_name("sources")


def source_packs(folder):
    """Knowledge taken from an original source document by hand (kb/sources/*.json): each pack names its system and
    source, and every entry's answer is the document's own text with its reference. Packs are added as reviewed."""
    if not folder.exists():
        return
    for path in sorted(folder.glob("*.json")):
        pack = json.loads(path.read_text(encoding="utf-8"))
        system = clean_space(pack["system"])
        items = [{"system": system, "topic": clean_space(e.get("topic", "")), "article": e.get("article"),
                  "question": clean_space(e["question"]), "answer": e["answer"].strip(), "flags": ["sourced"],
                  "source_rows": [], "variants": [clean_space(v) for v in e.get("variants", [])], "reviewed": True,
                  "source_file": path.name}
                 for e in pack["entries"]]
        yield pack, items

if __name__ == "__main__":
    print(json.dumps(build(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) > 3 else None),
                     ensure_ascii=False, indent=2))
