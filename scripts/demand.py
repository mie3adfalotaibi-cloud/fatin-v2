"""How Fatin handles questions employees really asked (eval/questions-*.jsonl): answered, asked to clarify, or not
found, and from which system. The banks carry no expected answer, so this measures coverage, not correctness.

    python scripts/demand.py eval/questions-v1.jsonl [--csv out.csv]
"""
import argparse
import collections
import csv
import dataclasses
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fatin.config import settings  # noqa: E402
from fatin.service import Engine  # noqa: E402
from fatin.storage import Store  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--csv")
    a = ap.parse_args()
    rows = [json.loads(line) for line in Path(a.file).read_text(encoding="utf-8").splitlines() if line.strip()]
    tmp = Path(tempfile.mkdtemp())
    cfg = dataclasses.replace(settings, database_url=f"sqlite:///{tmp / 'demand.db'}", use_embeddings=False, reload_check_seconds=0.0)
    state = Engine.build(cfg, Store(cfg.db_url, cfg.tz_offset_seconds), provider=None).current()
    kb, dialog = state.kb, state.dialog
    kinds, systems, out = collections.Counter(), collections.Counter(), []
    for r in rows:
        d = dialog.respond(r["q"])
        e = kb.entries[d.main] if d.main is not None else None
        kinds[d.kind] += 1
        if e:
            systems[kb.systems[e.system]] += 1
        out.append([r["n"], r["q"], d.kind, kb.systems[e.system] if e else "", e.question if e else ""])
    n = len(rows)
    print(f"{n} سؤالاً من {Path(a.file).name}")
    for k, v in kinds.most_common():
        print(f"  {k}: {v} ({v * 100 // n}%)")
    print("أكثر الأنظمة إجابة:")
    for s, v in systems.most_common(8):
        print(f"  {s}: {v}")
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["#", "السؤال", "القرار", "النظام", "البند الذي أجاب"])
            w.writerows(out)


if __name__ == "__main__":
    main()
