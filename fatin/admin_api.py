"""Dashboard API: operations (usage, quality, health) and development (knowledge, review loop,
evaluation, tuning, users, training data). Editors manage knowledge and reviews; admins everything."""
import csv
import io
import logging
import sys
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .config import ROOT
from .storage import KbConflict, rank
from .tuning import validate

log = logging.getLogger("fatin.admin")


class EntryIn(BaseModel):
    system: str = Field(min_length=2, max_length=200)
    question: str = Field(min_length=5, max_length=1000)
    answer: str = Field(min_length=2, max_length=5000)
    article: int | None = None


class EntryPatch(BaseModel):
    question: str | None = Field(default=None, max_length=1000)
    answer: str | None = Field(default=None, max_length=5000)
    system: str | None = Field(default=None, max_length=200)
    article: int | None = None
    status: str | None = None
    variants: list[str] | None = Field(default=None, max_length=20)
    note: str = Field(default="", max_length=300)
    version: int | None = None        # the version the editor opened; a mismatch is refused with 409


class ResolveIn(BaseModel):
    action: str                                   # edit_entry | new_entry | dismiss
    entry_id: str | None = None
    question: str | None = Field(default=None, max_length=1000)
    answer: str | None = Field(default=None, max_length=5000)
    system: str | None = Field(default=None, max_length=200)
    note: str = Field(default="", max_length=300)
    add_to_eval: bool = False


class PreviewIn(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    system: int | None = None
    previous: str | None = Field(default=None, max_length=1000)


class SystemIn(BaseModel):
    description: str | None = Field(default=None, max_length=500)
    position: int | None = None


class SuggestIn(BaseModel):
    entry_ids: list[str] = Field(max_length=5)


class CaseIn(BaseModel):
    type: str
    question: str = Field(min_length=1, max_length=1000)
    gold_entry_id: str | None = None
    prev: str | None = None


class EvalIn(BaseModel):
    with_llm: bool = False
    sample: int = Field(default=20, ge=1, le=200)


class UserIn(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    display_name: str = Field(default="", max_length=200)
    password: str = Field(min_length=12, max_length=256)
    role: str = "user"


class UserPatch(BaseModel):
    role: str | None = None
    active: bool | None = None
    password: str | None = Field(default=None, max_length=256)
    display_name: str | None = Field(default=None, max_length=200)


def safe(v):
    """A spreadsheet cell that starts like a formula is written as text (CSV injection)."""
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def make_router(engine, current_user) -> APIRouter:
    store, cfg = engine.store, engine.cfg
    r = APIRouter(prefix="/api/admin")

    def editor(u=Depends(current_user)):
        if rank(u["role"]) < rank("editor"):
            raise HTTPException(403, "هذه الصفحة للمحررين والمشرفين فقط")
        return u

    def admin(u=Depends(current_user)):
        if u["role"] != "admin":
            raise HTTPException(403, "هذه العملية للمشرفين فقط")
        return u

    def bad(exc):
        raise HTTPException(422, str(exc))

    # ---------------------------------------------------------------- operations
    @r.get("/overview")
    def overview(days: int = 30, u=Depends(editor)):
        days = max(1, min(days, 365))
        data = store.overview(days)
        st = engine.current()
        data["system"] = {"entries": len(st.kb.entries), "systems": len(st.kb.systems), "kb_version": st.kb.version,
                          "semantic": st.retriever.semantic is not None}
        return data

    @r.get("/health")
    def health(u=Depends(editor)):
        st = engine.current()
        model = engine.provider.health() if engine.provider else {"server": False}
        return {"database": store.ping(), "database_kind": "SQLite" if store.sqlite else "PostgreSQL",
                "provider": cfg.provider, "model_url": cfg.model_url, "chat_model": engine.tuning.chat_model,
                "embed_model": cfg.embed_model, "model": model, "entries": len(st.kb.entries),
                "semantic_index": st.retriever.semantic is not None, "kb_version": st.kb.version,
                "auth": cfg.auth, "max_concurrent": cfg.max_concurrent_generations, "schema": "alembic head"}

    @r.get("/conversations")
    def conversations(days: int = 7, filter: str = "all", q: str = "", offset: int = 0, u=Depends(editor)):
        try:
            return store.conversations(max(1, min(days, 365)), filter, q.strip()[:200], offset)
        except ValueError as exc:
            bad(exc)

    @r.get("/conversations/{cid}")
    def conversation(cid: int, u=Depends(editor)):
        conv = store.conversation(cid)
        if not conv:
            raise HTTPException(404, "المحادثة غير موجودة")
        store.audit(u["id"], "conversation.view", {"id": cid})      # reading an employee's conversation is recorded
        kb = engine.current().kb
        for m in conv["messages"]:
            m["sources"] = [kb.public_entry(kb.by_id[i]) for i in m["kb_ids"] if i in kb.by_id]
        return conv

    @r.get("/insights")
    def insights(days: int = 30, u=Depends(editor)):
        return store.insights(max(1, min(days, 365)))

    @r.get("/coverage")
    def coverage(days: int = 30, u=Depends(editor)):
        return {"days": days, "rows": store.coverage(max(1, min(days, 365)))}

    @r.get("/report.csv")
    def report_csv(days: int = 30, u=Depends(editor)):
        days = max(1, min(days, 365))
        o, cov = store.overview(days), store.coverage(days)
        k = o["kpis"]
        bot = (k["answers"] or 0) + (k["clarify"] or 0) + (k["not_found"] or 0)
        rows = [["تقرير فطين", f"آخر {days} يوماً"], [],
                ["المؤشر", "القيمة"], ["أسئلة الموظفين", k["questions"]], ["محادثات", k["conversations"]],
                ["أسئلة أُجيبت مباشرة (٪)", round(100 * k["answers"] / bot) if bot else ""],
                ["إجابات مفيدة (٪)", k["helpful_pct"] if k["helpful_pct"] is not None else ""], ["عدد التقييمات", k["rated"]],
                ["تقييم التجربة من ٥", k["session_avg"] if k["session_avg"] is not None else ""],
                ["صياغات مطابقة للمصدر (٪)", round(100 * k["grounded_rate"]) if k["grounded_rate"] is not None else ""],
                ["حالات طارئة أُبلغ عنها", k["urgent"]], ["بنود تنتظر المراجعة", k["open_reviews"] + k["open_gaps"]], [],
                ["النظام", "البنود", "نصوص المواد", "إجابات في الفترة", "مفيدة", "غير مفيدة", "نسبة الإفادة"]]
        rows += [[c["system"], c["entries"], c["article_texts"], c["answers"], c["up"], c["down"],
                  c["helpful_pct"] if c["helpful_pct"] is not None else ""] for c in cov]
        rows += [[], ["سبب عدم الرضا", "العدد"]] + [[x["reason"], x["n"]] for x in o["reasons"]]
        buf = io.StringIO()
        w = csv.writer(buf)
        for row in rows:
            w.writerow([safe(v) for v in row])
        store.audit(u["id"], "report.export", {"days": days})
        return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="fatin-report-{days}d.csv"'})

    # ---------------------------------------------------------------- review loop
    @r.get("/reviews")
    def reviews(kind: str = "rating", status: str = "open", u=Depends(editor)):
        if kind not in ("rating", "gap") or status not in ("open", "resolved", "dismissed"):
            bad("نوع أو حالة غير صالحة")
        st = engine.current()
        rows = store.review_queue(kind, status)
        for row in rows:
            row["sources"] = [st.kb.public_entry(st.kb.by_id[x]) | {"answer": st.kb.entries[st.kb.by_id[x]].answer}
                              for x in row["kb_ids"] if x in st.kb.by_id]
        return rows

    @r.post("/reviews/{item_id}/resolve")
    def resolve(item_id: int, body: ResolveIn, u=Depends(editor)):
        item = store.review_item(item_id)
        if not item or item["status"] != "open":
            raise HTTPException(404, "البند غير موجود أو تمت معالجته")
        entry_id = None
        try:
            if body.action == "dismiss":
                store.resolve_review(item_id, u["id"], "dismissed", body.note or "لا يحتاج تعديلاً")
                return {"ok": True}
            if body.action == "edit_entry":
                if not body.entry_id or not body.answer:
                    bad("اختر البند واكتب الإجابة المصححة")
                if not store.kb_update(body.entry_id, u["id"], note=body.note or f"تصحيح من المراجعة {item_id}",
                                       answer=body.answer, question=body.question):
                    raise HTTPException(404, "البند غير موجود")
                entry_id = body.entry_id
            elif body.action == "new_entry":
                if not body.answer or not body.system:
                    bad("اكتب الإجابة واختر النظام")
                entry_id = store.kb_create(body.system, body.question or item["question"] or "", body.answer, u["id"], source="correction")
            else:
                bad("إجراء غير معروف")
        except ValueError as exc:
            bad(exc)
        store.resolve_review(item_id, u["id"], "resolved", body.note or body.action, entry_id)
        if body.add_to_eval and item["question"]:
            store.add_eval_case("answer", item["question"], u["id"], gold_entry_id=entry_id)
        engine.refresh(force=True)
        return {"ok": True, "entry_id": entry_id}

    # ---------------------------------------------------------------- knowledge base
    @r.get("/kb")
    def kb_list(q: str = "", system: str | None = None, status: str = "active", flag: str | None = None,
                source: str | None = None, offset: int = 0, u=Depends(editor)):
        if status not in ("active", "disabled", "deleted", "any"):
            bad("حالة غير صالحة")
        return store.kb_search(q.strip()[:200], system, status, flag, source, max(0, offset))

    @r.get("/kb/{eid}")
    def kb_get(eid: str, u=Depends(editor)):
        e = store.kb_get(eid)
        if not e:
            raise HTTPException(404, "البند غير موجود")
        return e

    @r.post("/kb")
    def kb_create(body: EntryIn, u=Depends(editor)):
        try:
            eid = store.kb_create(body.system, body.question, body.answer, u["id"], article=body.article)
        except ValueError as exc:
            bad(exc)
        engine.refresh(force=True)
        return {"id": eid}

    @r.post("/kb/{eid}")
    def kb_update(eid: str, body: EntryPatch, u=Depends(editor)):
        try:
            ok = store.kb_update(eid, u["id"], note=body.note, expected_version=body.version, question=body.question,
                                 answer=body.answer, system=body.system, article=body.article, status=body.status,
                                 variants=body.variants)
        except KbConflict as exc:
            raise HTTPException(409, str(exc))
        except ValueError as exc:
            bad(exc)
        if not ok:
            raise HTTPException(404, "البند غير موجود أو لا تغيير")
        engine.refresh(force=True)
        return {"ok": True}

    @r.post("/kb/{eid}/approve")
    def kb_approve(eid: str, u=Depends(editor)):
        if not store.kb_clear_flags(eid, u["id"]):
            raise HTTPException(404, "البند غير موجود")
        engine.refresh(force=True)
        return {"ok": True}

    @r.post("/preview")
    def preview(body: PreviewIn, u=Depends(editor)):
        """Test console: how Fatin would decide on a question, with the retrieval signals. Nothing is stored."""
        st = engine.current()
        d = st.dialog.respond(body.question, body.system, body.previous)
        hits = st.retriever.retrieve(d.used_query or body.question, body.system).hits[:8]
        ent = lambda i: st.kb.public_entry(i) | {"answer": st.kb.entries[i].answer}
        return {"kind": d.kind, "confident": d.confident, "cover": round(d.cover, 3), "sem_sim": round(d.sem_sim, 3),
                "used_query": d.used_query, "main": ent(d.main) if d.main is not None else None,
                "sources": [ent(i) for i in d.sources], "options": [ent(i) for i in d.options],
                "systems": [st.kb.systems[s] for s in d.systems],
                "hits": [ent(h.i) | {"score": round(h.score, 3)} for h in hits]}

    @r.get("/systems")
    def systems(u=Depends(editor)):
        st = engine.current()
        rows = store.systems_overview()
        for row in rows:
            if row["name"] in st.kb.systems:
                s = st.kb.systems.index(row["name"])
                row["suggested"] = [st.kb.public_entry(i) for i in st.kb.suggested[s]]
            else:
                row["suggested"] = []
        return rows

    @r.post("/systems/{name}")
    def system_update(name: str, body: SystemIn, u=Depends(editor)):
        store.update_system(name, u["id"], body.description, body.position)
        engine.refresh(force=True)
        return {"ok": True}

    @r.post("/systems/{name}/suggestions")
    def suggestions(name: str, body: SuggestIn, u=Depends(editor)):
        st = engine.current()
        for eid in body.entry_ids:
            if eid not in st.kb.by_id or st.kb.systems[st.kb.entries[st.kb.by_id[eid]].system] != name:
                bad(f"البند {eid} ليس بنداً فعالاً في هذا النظام")
        store.set_suggestions(name, body.entry_ids, u["id"])
        engine.refresh(force=True)
        return {"ok": True}

    @r.get("/kb-review.csv")
    def review_csv(u=Depends(editor)):
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["id", "النظام", "السبب", "السؤال", "الإجابة"])
        for flag in ("conflict", "unstated", "text_artifact"):
            for row in store.kb_search(flag=flag, limit=200)["rows"]:
                w.writerow([safe(x) for x in (row["id"], row["system"], "، ".join(row["flags"]), row["question"], row["answer"])])
        return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": "attachment; filename=fatin-review.csv"})

    @r.get("/kb-official-overlap.csv")
    def official_overlap_csv(u=Depends(editor)):
        """Old entries on an article whose official text is now in Fatin, beside that text: keep, edit or stop each.
        Importing the official texts never touches them, so an old entry may still say what the article no longer says."""
        st = engine.current()
        kb = st.kb
        official = {(e.system, e.article): e for e in kb.entries if e.source == "official" and "article_text" in e.flags}
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["id", "النظام", "المادة", "السؤال", "الإجابة القديمة", "نص المادة الرسمي", "القرار (إبقاء/تعديل/إيقاف)"])
        n = 0
        for e in kb.entries:
            o = official.get((e.system, e.article)) if e.article else None
            if o is None or e.source == "official" or e.id.startswith("KT-"):
                continue
            w.writerow([safe(x) for x in (e.id, kb.systems[e.system], e.article, e.question, e.answer, o.answer, "")])
            n += 1
        store.audit(u["id"], "kb.overlap_export", {"rows": n})
        return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": "attachment; filename=fatin-old-vs-official.csv"})

    @r.post("/kb/rebuild")
    def kb_rebuild(u=Depends(admin)):
        """Re-clean data/raw/chat_data.jsonl (with data/review/decisions.csv) and import it. Dashboard edits are kept."""
        sys.path.insert(0, str(ROOT / "kb"))
        from build_kb import build
        from .service import import_build, import_official
        report = build(cfg.data_dir / "raw" / "chat_data.jsonl", cfg.build_dir, cfg.data_dir / "review" / "decisions.csv")
        stats = import_build(store, cfg, u["id"])
        official = import_official(store, u["id"])
        engine.refresh(force=True)
        return {"build": report, "import": stats, "official": official}

    # ---------------------------------------------------------------- evaluation
    @r.get("/eval/cases")
    def eval_cases(u=Depends(editor)):
        return store.eval_cases()

    @r.post("/eval/cases")
    def eval_case_add(body: CaseIn, u=Depends(editor)):
        try:
            return {"id": store.add_eval_case(body.type, body.question, u["id"], body.gold_entry_id, body.prev)}
        except ValueError as exc:
            bad(exc)

    @r.delete("/eval/cases/{cid}")
    def eval_case_del(cid: int, u=Depends(editor)):
        store.delete_eval_case(cid, u["id"])
        return {"ok": True}

    @r.get("/eval/runs")
    def eval_runs(u=Depends(editor)):
        running = store.get_settings().get("eval_running")
        from .evaluation import TARGETS
        return {"running": bool(running and time.time() - running < 3600), "runs": store.eval_runs(), "targets": TARGETS}

    @r.post("/eval/run")
    def eval_run(body: EvalIn, u=Depends(editor)):
        running = store.get_settings().get("eval_running")
        if running and time.time() - running < 3600:
            raise HTTPException(409, "يوجد تقييم قيد التشغيل")
        store.set_settings({"eval_running": time.time()}, u["id"])

        def work():
            from .evaluation import run
            try:
                res = run(engine, body.with_llm, body.sample)
                store.save_eval_run(res["metrics"] | {"phrased": res["phrased"]}, res["failures"],
                                    engine.tuning.as_dict(), engine.current().kb.version, u["id"])
            except Exception:
                log.exception("evaluation failed")
            finally:
                store.set_settings({"eval_running": 0})
        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    # ---------------------------------------------------------------- settings, users, audit, training
    @r.get("/settings")
    def get_settings(u=Depends(editor)):
        models = []
        try:
            models = engine.provider.models() if engine.provider else []
        except Exception:
            pass
        return {"tuning": engine.tuning.as_dict(), "available_models": models}

    @r.post("/settings")
    def set_settings(values: dict, u=Depends(admin)):
        try:
            clean = validate(values)
        except (ValueError, TypeError) as exc:
            bad(exc)
        current = store.get_settings().get("tuning") or {}
        store.set_settings({"tuning": current | clean}, u["id"])
        engine.refresh(force=True)
        return {"tuning": engine.tuning.as_dict()}

    @r.get("/users")
    def users(u=Depends(admin)):
        return store.list_users()

    @r.post("/users")
    def user_create(body: UserIn, u=Depends(admin)):
        try:
            return {"id": store.create_user(body.username, body.display_name, body.password, body.role, by=u["id"])}
        except ValueError as exc:
            bad(exc)

    @r.post("/users/{uid}")
    def user_update(uid: int, body: UserPatch, u=Depends(admin)):
        if uid == u["id"] and (body.active is False or (body.role and body.role != "admin")):
            bad("لا يمكنك إيقاف حسابك أو إنزال صلاحيتك بنفسك")
        try:
            store.update_user(uid, u["id"], body.role, body.active, body.password, body.display_name)
        except ValueError as exc:
            bad(exc)
        return {"ok": True}

    @r.get("/audit")
    def audit(u=Depends(admin)):
        return store.audit_entries()

    @r.post("/training/export")
    def training_export(u=Depends(admin)):
        from .training import export
        m = export(engine, cfg.data_dir / "training")
        store.audit(u["id"], "training.export", {k: m[k] for k in ("train", "val", "dpo_pairs")})
        return m

    return r
