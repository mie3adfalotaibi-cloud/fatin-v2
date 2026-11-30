"""`python -m fatin doctor`: measure the server Fatin runs on and recommend settings.

The operating servers' specifications are not known in advance, so the recommendation is computed
from what this command measures on them: CPU, memory, GPU, database latency, search latency, and —
the number that decides everything — how fast the model server phrases an answer.
"""
import json
import os
import platform
import shutil
import statistics
import subprocess  # nosec B404 - fixed command (nvidia-smi), no user input
import time
from pathlib import Path

PROBE_Q = "ما المدة الدنيا التي يجب قضاءها في رتبة نقيب للترقية إلى رتبة رائد؟"


def _mem_gb() -> tuple[float | None, float | None]:
    try:
        info = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines() if ":" in line)
        kb = lambda k: int(info[k].strip().split()[0]) / 1048576  # noqa: E731
        return round(kb("MemTotal"), 1), round(kb("MemAvailable"), 1)
    except (OSError, KeyError, ValueError):
        return None, None


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def _gpus() -> list[dict]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],  # nosec B603
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in out.strip().splitlines():
        name, mem = [x.strip() for x in line.split(",", 1)]
        gpus.append({"name": name, "memory_gb": round(int(mem) / 1024, 1)})
    return gpus


def measure_model(engine, runs: int = 2) -> dict:
    """Time to first word and total time for a typical answer, phrased by the configured model."""
    from .prompting import build_messages
    from .providers import ModelError
    st = engine.current()
    d = st.dialog.respond(PROBE_Q)
    if d.kind != "answer" or engine.provider is None:
        return {"ok": False, "error": "no answer to phrase or no model server configured"}
    kb = st.kb
    srcs = [{"system": kb.systems[kb.entries[i].system], "article": kb.entries[i].article,
             "question": kb.entries[i].question, "answer": kb.entries[i].answer} for i in d.sources]
    first, total, words = [], [], []
    try:
        if engine.provider is not None and hasattr(engine.provider, "embed"):
            t = time.perf_counter(); engine.provider.embed([PROBE_Q]); emb = time.perf_counter() - t
        else:
            emb = None
        for _ in range(runs):
            t0, t1, text = time.perf_counter(), None, ""
            for piece in engine.provider.chat_stream(build_messages(PROBE_Q, srcs), engine.tuning.chat_model):
                if t1 is None and piece.strip():
                    t1 = time.perf_counter()
                text += piece
            total.append(time.perf_counter() - t0)
            first.append((t1 or time.perf_counter()) - t0)
            words.append(len(text.split()))
    except (ModelError, Exception) as exc:  # the report must still come out when the model server is down
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "first_word_s": round(statistics.median(first), 2), "answer_s": round(statistics.median(total), 2),
            "words": int(statistics.median(words)), "embed_s": round(emb, 3) if emb is not None else None,
            "chat_model": engine.tuning.chat_model}


def recommend(cpus: int, mem_gb: float | None, gpus: list, model: dict, peak_users: int, questions_per_user_min: float,
              target_wait_s: float = 20.0) -> dict:
    """Settings for the measured hardware. Arrivals at the peak = peak_users × questions per minute each."""
    workers = max(1, min(8, cpus))
    rec = {"FATIN_WORKERS": workers, "FATIN_QUEUE_WAIT": int(target_wait_s)}
    arrivals_min = peak_users * questions_per_user_min
    if not model.get("ok"):
        rec.update({"FATIN_USE_LLM": 0, "FATIN_MAX_CONCURRENT": 1})
        return {"settings": rec, "phrasing_at_peak": False, "verdict": "no_model",
                "why": "خادم النماذج غير متاح: تُعرض الإجابات من نص المصدر مباشرة حتى يُشغّل."}
    answer_s = max(0.5, model["answer_s"])
    # parallel generations the model server sustains: a GPU batches several, a CPU serves about one per socket
    parallel = (4 if gpus else 1)
    capacity_min = parallel * 60 / answer_s                 # answers per minute the model server can phrase
    rec["FATIN_MAX_CONCURRENT"] = max(1, parallel // workers) if workers <= parallel else 1
    if gpus:
        rec["OLLAMA_NUM_PARALLEL"] = parallel
    share = min(1.0, capacity_min / max(arrivals_min, 0.1))
    if share >= 1.0 and answer_s <= target_wait_s:
        verdict, why = "ok", "العتاد يصوغ كل الإجابات في الذروة."
    elif share >= 0.5:
        verdict, why = "partial", f"يصوغ النموذج نحو {round(share * 100)}٪ من إجابات الذروة، والبقية تُعرض من المصدر مباشرة."
    else:
        verdict, why = "insufficient", ("العتاد لا يكفي للصياغة في الذروة؛ يُنصح بإيقاف الصياغة (FATIN_USE_LLM=0) "
                                         "أو بخادم نماذج بمعالج رسومي.")
        rec["FATIN_USE_LLM"] = 0
    if mem_gb is not None and mem_gb < 16 and not gpus:
        why += " الذاكرة أقل من ١٦ GB: نموذج 8B على المعالج سيكون بطيئاً، فاستخدم نموذجاً أصغر أو خادماً أكبر."
    return {"settings": rec, "phrasing_at_peak": verdict == "ok", "verdict": verdict, "why": why,
            "capacity_answers_per_min": round(capacity_min, 1), "peak_questions_per_min": round(arrivals_min, 1)}


def run(engine, peak_users: int = 30, questions_per_user_min: float = 1.0, runs: int = 2) -> dict:
    cfg = engine.cfg
    mem_total, mem_avail = _mem_gb()
    disk = shutil.disk_usage(cfg.data_dir if cfg.data_dir.exists() else Path("."))
    t = time.perf_counter(); db_ok = engine.store.ping(); db_ms = (time.perf_counter() - t) * 1000
    st = engine.current()
    lat = []
    for q in (PROBE_Q, "كم مدة الإجازة الاعتيادية للضابط؟", "الترقية", "كيف الطقس اليوم؟", "وش يصير لو استقلت؟") * 10:
        t = time.perf_counter(); st.dialog.respond(q); lat.append((time.perf_counter() - t) * 1000)
    lat.sort()
    hw = {"cpu": _cpu_model(), "cpus": os.cpu_count() or 1, "memory_gb": mem_total, "memory_free_gb": mem_avail,
          "disk_free_gb": round(disk.free / 1e9, 1), "gpus": _gpus(), "python": platform.python_version(),
          "os": f"{platform.system()} {platform.release()}"}
    model = measure_model(engine, runs)
    report = {
        "measured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "hardware": hw,
        "database": {"kind": "SQLite" if engine.store.sqlite else "PostgreSQL", "ok": db_ok, "ping_ms": round(db_ms, 1)},
        "search": {"entries": len(st.kb.entries), "semantic": st.retriever.semantic is not None,
                   "p50_ms": round(lat[len(lat) // 2], 1), "p95_ms": round(lat[int(len(lat) * 0.95)], 1)},
        "model": model,
        "peak": {"users": peak_users, "questions_per_user_per_min": questions_per_user_min},
    }
    report["recommendation"] = recommend(hw["cpus"], mem_total, hw["gpus"], model, peak_users, questions_per_user_min,
                                         cfg.queue_wait_seconds)
    out = cfg.data_dir / "doctor"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"doctor-{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                                                         encoding="utf-8")
    return report
