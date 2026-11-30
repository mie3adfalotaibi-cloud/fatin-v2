"""Knowledge taken by hand from an original source (kb/sources/*.json) enters the build with its reference."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "kb"))
import build_kb  # noqa: E402

PACK = ROOT / "kb" / "sources" / "aicg-1-2026.json"


def test_ai_cybersecurity_pack_is_complete_and_cites_every_guideline():
    pack = json.loads(PACK.read_text(encoding="utf-8"))
    assert pack["source"]["code"] == "AICG-1:2026" and "مسودة" in pack["source"]["status"]
    answers = [e["answer"] for e in pack["entries"]]
    codes = {f"{a}-{b}-{c}" for a, b, n in ((1, 1, 2), (1, 2, 7), (1, 3, 2), (1, 4, 2), (2, 1, 3), (2, 2, 3), (2, 3, 2), (2, 4, 4),
                                            (2, 5, 2), (2, 6, 3), (2, 7, 3), (2, 8, 3), (2, 9, 1), (3, 1, 1), (4, 1, 4)) for c in range(1, n + 1)}
    assert len(codes) == 42                                    # the document: 4 main components, 15 sub-components, 42 guidelines
    for code in codes:
        assert any(f"الإرشاد {code} " in a for a in answers), code
    assert all("المصدر:" in a for a in answers)


def test_packs_enter_the_build_without_changing_existing_entries(tmp_path):
    raw = tmp_path / "raw.jsonl"
    raw.write_text(json.dumps({"messages": [{"role": "user", "content": "ما مدة الإجازة الاعتيادية للضابط؟"},
                                            {"role": "assistant", "content": "خمسة وأربعون يوماً في السنة."}],
                               "category": "نظام خدمة الضباط", "subcategory": "المادة 88"}, ensure_ascii=False) + "\n", encoding="utf-8")
    report = build_kb.build(raw, tmp_path / "out")
    entries = [json.loads(l) for l in (tmp_path / "out" / "kb.jsonl").read_text(encoding="utf-8").splitlines()]
    pack = [e for e in entries if e["system"] == "إرشادات الأمن السيبراني للذكاء الاصطناعي"]
    assert len(pack) == len(json.loads(PACK.read_text(encoding="utf-8"))["entries"])
    packs = sorted((ROOT / "kb" / "sources").glob("*.json"))
    assert report["source_entries"] == sum(len(json.loads(p.read_text(encoding="utf-8"))["entries"]) for p in packs)
    assert all(e["flags"] == ["sourced"] for e in pack)        # a pack entry is marked as coming from a source
    systems = json.loads((tmp_path / "out" / "systems.json").read_text(encoding="utf-8"))
    cyber = next(s for s in systems if s["name"] == "إرشادات الأمن السيبراني للذكاء الاصطناعي")
    assert "الهيئة الوطنية للأمن السيبراني" in cyber["description"] and len(cyber["suggested"]) == 5
