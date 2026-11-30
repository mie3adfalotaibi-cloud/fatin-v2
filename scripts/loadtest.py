"""Load test: N simulated employees asking at the same time, end to end through /api/chat.

    python scripts/loadtest.py --url https://fatin.internal --users 50 --questions 5 \
        --username loadtest --password '...' [--insecure]

All simulated users share one test account (create it with: python -m fatin create-user loadtest),
so raise its rate limit for the test (FATIN_RATE_LIMIT) or use --pause. Reports time to first
token, total time and fallbacks per percentile — the numbers capacity planning needs.
"""
import argparse
import asyncio
import json
import random
import statistics
import time

import httpx

QUESTIONS = [
    "ما المدة الدنيا للترقية من نقيب إلى رائد؟", "كم مدة الإجازة الاعتيادية للضابط؟", "من يصدر قرار الترقية للضباط؟",
    "ما شروط الابتعاث للدراسة؟", "متى يستحق الفرد العلاوة السنوية؟", "ما عقوبة التأخر عن الدوام؟",
    "كيف أعتمد الخطاب في منجز؟", "هل يجوز الجمع بين بدلين؟", "ما مدة الإجازة المرضية بأجر كامل؟", "الترقية",
]


def pct(values, p):
    if not values:
        return None
    values = sorted(values)
    return round(values[min(len(values) - 1, int(len(values) * p))], 2)


async def one_user(client, args, stats, uid):
    conv = None
    for n in range(args.questions):
        q = random.choice(QUESTIONS)
        t0, first, kind, fallback = time.perf_counter(), None, None, None
        try:
            async with client.stream("POST", "/api/chat", json={"question": q, "conversation_id": conv},
                                     headers={"X-Fatin": "1"}, timeout=args.timeout) as r:
                if r.status_code != 200:
                    stats["errors"].append(f"{r.status_code}")
                    continue
                event = None
                async for line in r.aiter_lines():
                    if line.startswith("event: "):
                        event = line[7:]
                    elif line.startswith("data: "):
                        d = json.loads(line[6:])
                        if event == "meta":
                            conv, kind = d["conversation_id"], d["kind"]
                            if kind != "answer":
                                first = time.perf_counter() - t0
                        elif event in ("token", "replace") and first is None:
                            first = time.perf_counter() - t0
                        if event == "replace" and d.get("note"):
                            fallback = d["note"][:40]
            total = time.perf_counter() - t0
            stats["total"].append(total)
            if first is not None:
                stats["first"].append(first)
            stats["kinds"][kind] = stats["kinds"].get(kind, 0) + 1
            if fallback:
                stats["fallbacks"][fallback] = stats["fallbacks"].get(fallback, 0) + 1
        except Exception as exc:                       # network errors are part of the result
            stats["errors"].append(type(exc).__name__)
        if args.pause:
            await asyncio.sleep(random.uniform(0, args.pause))


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--users", type=int, default=20)
    ap.add_argument("--questions", type=int, default=3)
    ap.add_argument("--username", default="loadtest")
    ap.add_argument("--password", required=True)
    ap.add_argument("--pause", type=float, default=2.0, help="max random think time between questions (s)")
    ap.add_argument("--timeout", type=float, default=300)
    ap.add_argument("--insecure", action="store_true", help="skip TLS verification (self-signed test certificates)")
    args = ap.parse_args()

    stats = {"total": [], "first": [], "kinds": {}, "fallbacks": {}, "errors": []}
    clients = []
    for _ in range(args.users):
        c = httpx.AsyncClient(base_url=args.url, verify=not args.insecure, timeout=args.timeout)
        r = await c.post("/api/login", json={"username": args.username, "password": args.password}, headers={"X-Fatin": "1"})
        r.raise_for_status()
        clients.append(c)
    t0 = time.perf_counter()
    await asyncio.gather(*(one_user(c, args, stats, i) for i, c in enumerate(clients)))
    wall = time.perf_counter() - t0
    for c in clients:
        await c.aclose()
    done = len(stats["total"])
    print(json.dumps({
        "users": args.users, "questions_sent": args.users * args.questions, "completed": done,
        "wall_seconds": round(wall, 1), "throughput_per_min": round(done / wall * 60, 1) if wall else None,
        "first_token_s": {"p50": pct(stats["first"], 0.5), "p90": pct(stats["first"], 0.9), "p99": pct(stats["first"], 0.99)},
        "total_s": {"p50": pct(stats["total"], 0.5), "p90": pct(stats["total"], 0.9), "p99": pct(stats["total"], 0.99),
                    "mean": round(statistics.mean(stats["total"]), 2) if stats["total"] else None},
        "decisions": stats["kinds"], "fallbacks": stats["fallbacks"],
        "errors": {e: stats["errors"].count(e) for e in set(stats["errors"])},
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
