"""Command line: python -m fatin <command>

  migrate          create or upgrade the database schema (also done automatically on start)
  build-kb         clean data/raw/chat_data.jsonl, apply expert decisions, import into the database (with the approved official articles)
  create-user      add a local account (use --role editor|admin)
  reset-password   set a new password for a local account (also unlocks it)
  serve            start the web server (FATIN_WORKERS processes)
  eval             run the evaluation set and print the quality metrics (--llm to include phrasing)
  export-training  write fine-tuning datasets to data/training/
  import-articles  load official article texts from the institution's table (CSV or .xlsx); --template writes an empty one
  doctor           measure this server (CPU, memory, GPU, database, search, model speed) and recommend settings
"""
import argparse
import getpass
import json
import logging
import sys
from pathlib import Path

from .config import ROOT, settings


def main(argv=None):
    p = argparse.ArgumentParser(prog="fatin")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    b = sub.add_parser("build-kb")
    b.add_argument("--raw", default=str(settings.data_dir / "raw" / "chat_data.jsonl"))
    b.add_argument("--decisions", default=str(settings.data_dir / "review" / "decisions.csv"))
    u = sub.add_parser("create-user")
    u.add_argument("username")
    u.add_argument("--name", default=None)
    u.add_argument("--role", default="user", choices=["user", "editor", "admin"])
    u.add_argument("--admin", action="store_true", help="shortcut for --role admin")
    rp = sub.add_parser("reset-password")
    rp.add_argument("username")
    sub.add_parser("serve")
    e = sub.add_parser("eval")
    e.add_argument("--llm", action="store_true", help="also phrase answers with the model")
    e.add_argument("--sample", type=int, default=20)
    sub.add_parser("export-training")
    ia = sub.add_parser("import-articles")
    ia.add_argument("file", help="CSV (UTF-8) or .xlsx with the template headings; with --template, the file to write")
    ia.add_argument("--dry-run", action="store_true", help="check the table and report, change nothing")
    ia.add_argument("--template", action="store_true", help="write an empty table with the headings and stop")
    ia.add_argument("--allow-new-system", action="store_true", help="accept system names the knowledge base does not have yet")
    dr = sub.add_parser("doctor")
    dr.add_argument("--peak", type=int, default=30, help="employees asking at the same moment at the peak")
    dr.add_argument("--rate", type=float, default=1.0, help="questions per employee per minute at the peak")
    dr.add_argument("--runs", type=int, default=2)
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    from .storage import Store

    if a.cmd == "migrate":
        s = Store(settings.db_url, settings.tz_offset_seconds)
        print("schema up to date:", s.url.split("@")[-1])
    elif a.cmd == "build-kb":
        sys.path.insert(0, str(ROOT / "kb"))
        from build_kb import build
        from .service import import_build, import_official
        report = build(Path(a.raw), settings.build_dir, Path(a.decisions))
        store = Store(settings.db_url, settings.tz_offset_seconds)
        stats = import_build(store, settings)
        official = import_official(store)
        print(json.dumps({"build": report, "import": stats, "official": official}, ensure_ascii=False, indent=2))
    elif a.cmd == "import-articles":
        from . import articles
        path = Path(a.file)
        if a.template:
            articles.template(path)
            print("كُتب القالب:", path)
            return
        try:
            parsed = articles.parse(articles.read_table(path))
        except (OSError, ValueError) as exc:
            sys.exit(str(exc))
        store = Store(settings.db_url, settings.tz_offset_seconds)
        known = set(store.kb_active()[1])
        unknown = sorted({r.system for r in parsed.rows} - known)
        for line, why in parsed.errors:
            print(f"خطأ، السطر {line}: {why}")
        for line, why in parsed.pending:
            print(f"لم يُستورد (غير معتمد)، السطر {line}: {why}")
        if unknown and not a.allow_new_system:
            print("أسماء أنظمة غير موجودة في قاعدة المعرفة: " + "، ".join(unknown))
            print("صحّح الاسم ليطابق الموجود، أو أعد التشغيل مع --allow-new-system إن كان نظاماً جديداً فعلاً.")
            print("الأنظمة الموجودة: " + "، ".join(sorted(known)))
            sys.exit(1)
        summary = {"approved_rows": len(parsed.rows), "pending": len(parsed.pending), "errors": len(parsed.errors)}
        if a.dry_run:
            print(json.dumps(summary | {"dry_run": True}, ensure_ascii=False, indent=2))
            return
        stats = articles.import_rows(store, parsed)
        print(json.dumps(summary | stats, ensure_ascii=False, indent=2))
        print("يلتقط فطين التحديث تلقائياً خلال ثوانٍ دون إعادة تشغيل.")
    elif a.cmd == "create-user":
        pw = getpass.getpass("كلمة المرور: ")
        if pw != getpass.getpass("أعد كتابة كلمة المرور: "):
            sys.exit("كلمتا المرور غير متطابقتين")
        try:
            Store(settings.db_url, settings.tz_offset_seconds).create_user(
                a.username, a.name or a.username, pw, "admin" if a.admin else a.role)
        except ValueError as exc:
            sys.exit(str(exc))
        print("تم إنشاء المستخدم", a.username)
    elif a.cmd == "reset-password":
        store = Store(settings.db_url, settings.tz_offset_seconds)
        user = next((x for x in store.list_users() if x["username"] == a.username.strip().lower()), None)
        if user is None:
            sys.exit(f"لا يوجد مستخدم باسم {a.username}")
        if user["external"]:
            sys.exit("هذا الحساب يدخل بحساب الشبكة؛ كلمة مروره تُغيّر من الدليل المؤسسي")
        pw = getpass.getpass("كلمة المرور الجديدة: ")
        if pw != getpass.getpass("أعد كتابة كلمة المرور: "):
            sys.exit("كلمتا المرور غير متطابقتين")
        try:
            store.update_user(user["id"], None, password=pw)
        except ValueError as exc:
            sys.exit(str(exc))
        print("تم تغيير كلمة مرور", user["username"])
    elif a.cmd == "serve":
        import uvicorn
        Store(settings.db_url, settings.tz_offset_seconds)        # migrate once before forking workers
        uvicorn.run("fatin.api:app_factory", factory=True, host=settings.host, port=settings.port,
                    workers=settings.workers, log_level="info", timeout_keep_alive=30,
                    # keep the real peer address: header sign-on and /metrics trust the proxy itself, never X-Forwarded-For
                    proxy_headers=False)
    elif a.cmd == "eval":
        from .evaluation import TARGETS, run, seed_cases
        from .service import Engine
        engine = Engine.build(settings)
        seed_cases(engine.store, ROOT / "eval" / "eval_set.jsonl")
        res = run(engine, a.llm, a.sample)
        for k, v in res["metrics"].items():
            flag = ("  ✓" if v >= TARGETS[k] else f"  ✗ (الهدف {TARGETS[k]})") if k in TARGETS else ""
            print(f"{k:16s} {v}{flag}")
        if res["failures"]:
            print("\nأخطاء:")
            for f in res["failures"]:
                print(f"  - [{f['type']}] {f['question']} — {f['problem']}")
        engine.store.save_eval_run(res["metrics"] | {"phrased": res["phrased"]}, res["failures"],
                                   engine.tuning.as_dict(), engine.state.kb.version, None)
    elif a.cmd == "doctor":
        from .doctor import run as doctor
        from .service import Engine
        r = doctor(Engine.build(settings), a.peak, a.rate, a.runs)
        hw, m, rec = r["hardware"], r["model"], r["recommendation"]
        gpu = "، ".join(f"{g['name']} ({g['memory_gb']} GB)" for g in hw["gpus"]) or "لا يوجد"
        print(f"المعالج: {hw['cpu']} × {hw['cpus']} · الذاكرة: {hw['memory_gb']} GB · المعالج الرسومي: {gpu}")
        print(f"قاعدة البيانات: {r['database']['kind']} ({r['database']['ping_ms']} ملّي ثانية) · "
              f"البحث: p95 {r['search']['p95_ms']} ملّي ثانية، الدلالي {'مفعّل' if r['search']['semantic'] else 'غير مفعّل'}")
        if m.get("ok"):
            print(f"النموذج {m['chat_model']}: أول كلمة {m['first_word_s']} ث، الإجابة كاملة {m['answer_s']} ث ({m['words']} كلمة)")
        else:
            print(f"النموذج: غير متاح — {m.get('error')}")
        print(f"\nالذروة: {a.peak} موظفاً × {a.rate} سؤال/دقيقة → {rec.get('peak_questions_per_min', '—')} سؤالاً في الدقيقة؛ "
              f"قدرة الصياغة {rec.get('capacity_answers_per_min', '—')} إجابة في الدقيقة")
        print("الحكم:", rec["why"])
        print("الإعدادات المقترحة لملف .env:")
        for k, v in rec["settings"].items():
            print(f"  {k}={v}")
    elif a.cmd == "export-training":
        from .service import Engine
        from .training import export
        m = export(Engine.build(settings), settings.data_dir / "training")
        print(json.dumps(m, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
