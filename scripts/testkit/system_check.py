"""System check: every part of a running Fatin outside the answers themselves, through its real HTTP interface.

    python scripts/testkit/system_check.py --url http://127.0.0.1:8000 --admin t.admin --editor t.editor --user t.user \
        --password '...' [--mock http://127.0.0.1:8100] [--portal https://portal.example.sa]

The three accounts must exist (python -m fatin create-user). Run it on a test install: it creates and deletes
knowledge-base entries, forms and a user, and it locks the made-up account «ghost.check» for 15 minutes.
With --mock (scripts/testkit/mock_model.py) it also checks the phrasing path: a faithful reply, an invented number,
a leaked instruction, a model error and a timeout.
Writes data/acceptance/system.json and prints one line per check.
"""
import argparse
import base64
import io
import json
import re
import sys
import time
import zipfile
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent.parent
H = {"X-Fatin": "1"}
RESULTS = []


def check(area, name, ok, detail=""):
    RESULTS.append({"area": area, "check": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("✓" if ok else "✗"), f"[{area}] {name}", ("" if ok else f" — {detail}"))
    return ok


def events(r):
    out = []
    for block in r.text.strip().split("\n\n"):
        ev = re.search(r"^event: (\w+)", block, re.M)
        da = re.search(r"^data: (.*)$", block, re.M)
        if ev and da:
            out.append((ev.group(1), json.loads(da.group(1))))
    return out


def chat(c, q, conv=None):
    r = c.post("/api/chat", json={"question": q, "conversation_id": conv}, headers=H)
    if r.status_code != 200:
        return r.status_code, {}, "", []
    ev = events(r)
    meta = next((d for e, d in ev if e == "meta"), {})
    text = meta.get("text") or ""
    for e, d in ev:
        if e == "token":
            text += d["t"]
        elif e == "replace":
            text = d["text"]
    return 200, meta, text, ev


def login(url, user, pw):
    c = httpx.Client(base_url=url, timeout=120)
    r = c.post("/api/login", json={"username": user, "password": pw}, headers=H)
    return c, r


def tiny_pdf():
    return (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")


def docx(with_macro=False):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("word/document.xml", "<w:document/>")
        if with_macro:
            z.writestr("word/vbaProject.bin", b"\x00macro")
    return buf.getvalue()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--admin", required=True)
    ap.add_argument("--editor", required=True)
    ap.add_argument("--user", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--mock")
    ap.add_argument("--portal", default="")
    a = ap.parse_args()
    U = a.url

    # ------------------------------------------------------------------ probes, headers
    A = "التشغيل والأمان"
    v = httpx.Client(base_url=U, timeout=60)
    check(A, "healthz يرد", v.get("/healthz").status_code == 200)
    check(A, "readyz يرد (قاعدة البيانات وقاعدة المعرفة جاهزتان)", v.get("/readyz").status_code == 200)
    check(A, "metrics متاحة من الجهاز نفسه", v.get("/metrics").status_code == 200)
    for p in ("/docs", "/openapi.json", "/redoc"):
        check(A, f"{p} غير مكشوف", v.get(p).status_code == 404)
    page = v.get("/")
    h = page.headers
    check(A, "صفحة المحادثة تفتح", page.status_code == 200 and "فطين" in page.text)
    check(A, "سياسة أمن المحتوى (CSP) موجودة", "default-src" in h.get("content-security-policy", ""), h.get("content-security-policy"))
    check(A, "X-Content-Type-Options: nosniff", h.get("x-content-type-options") == "nosniff")
    check(A, "Referrer-Policy: no-referrer", h.get("referrer-policy") == "no-referrer")
    if a.portal:
        fa = re.search(r"frame-ancestors ([^;]*)", h.get("content-security-policy", ""))
        check(A, "المحادثة تُضمَّن في البوابة المعتمدة فقط", fa and a.portal in fa.group(1).split() and "*" not in fa.group(1),
              h.get("content-security-policy"))
    adm = v.get("/admin")
    check(A, "لوحة التحكم لا تُضمَّن في أي إطار", adm.headers.get("x-frame-options") == "DENY"
          and "frame-ancestors 'none'" in adm.headers.get("content-security-policy", ""))
    check(A, "ردود الواجهة البرمجية لا تُخزَّن مؤقتاً", v.get("/api/me").headers.get("cache-control") == "no-store")
    r = v.post("/api/chat", json={"question": "كم اجازة الضابط"})
    check(A, "طلب كتابة دون ترويسة X-Fatin يُرفض (حماية CSRF)", r.status_code == 403, r.status_code)

    # ------------------------------------------------------------------ visitor (portal mode)
    A = "الزائر (وضع البوابة)"
    me = v.get("/api/me").json()
    check(A, "زيارة أولى تفتح جلسة زائر دون تسجيل دخول", me.get("authenticated") and me.get("role") == "visitor", me)
    sy = v.get("/api/systems").json()
    check(A, "قائمة الأنظمة تظهر", len(sy.get("systems", [])) >= 10, len(sy.get("systems", [])))
    check(A, "الزائر لا يرى عدد بنود كل نظام", all("entries" not in s for s in sy["systems"]))
    check(A, "الزائر ممنوع من لوحة التحكم", v.get("/api/admin/overview").status_code in (401, 403))
    st, meta, text, _ = chat(v, "كم يوم اجازة الضابط السنوية؟")
    check(A, "سؤال نظامي يُجاب بمصدره", st == 200 and meta.get("kind") == "answer" and meta.get("source", {}).get("article") == 88, meta.get("source"))
    check(A, "الإجابة تعرض نص المادة الرسمي", meta.get("source", {}).get("official") is True and "خمسة وأربعون" in (meta["source"].get("text") or ""))
    conv, mid = meta.get("conversation_id"), meta.get("message_id")
    r = v.post("/api/rate", json={"message_id": mid, "value": "down", "reason": "ناقصة"}, headers=H)
    check(A, "تقييم الإجابة بغير مفيدة مع السبب", r.status_code == 200, r.text)
    r = v.post("/api/rate", json={"message_id": mid, "value": "down", "reason": "سبب مختلق"}, headers=H)
    check(A, "سبب تقييم غير معروف يُرفض", r.status_code == 422)
    r = v.post("/api/rate-session", json={"conversation_id": conv, "score": 4, "comment": "تجربة"}, headers=H)
    check(A, "تقييم المحادثة كاملة", r.status_code == 200, r.text)
    st, *_ = chat(v, "س" * 1200)
    check(A, "سؤال أطول من الحد يُرفض برسالة واضحة", st == 422, st)
    burst = httpx.Client(base_url=U, timeout=60)
    burst.get("/api/me")
    codes = [chat(burst, f"كم اجازة الضابط العرضية {i}")[0] for i in range(14)]
    check(A, "حد الأسئلة في الدقيقة لكل شخص (429 بعد الحد)", 429 in codes and codes[0] == 200, codes)

    # ------------------------------------------------------------------ sign-in
    A = "الدخول والصلاحيات"
    c, r = login(U, a.admin, "كلمة-خاطئة-تماماً")
    check(A, "كلمة مرور خاطئة تُرفض", r.status_code == 401)
    codes = [login(U, "ghost.check", "x" * 12)[1].status_code for _ in range(11)]
    check(A, "حساب يُقفل مؤقتاً بعد محاولات فاشلة متتالية", codes[-1] == 429, codes)
    ca, r = login(U, a.admin, a.password)
    check(A, "دخول المشرف", r.status_code == 200, r.text)
    ck = r.headers.get("set-cookie", "")
    check(A, "كعكة الجلسة HttpOnly وSameSite=Strict", "httponly" in ck.lower() and "samesite=strict" in ck.lower(), ck)
    check(A, "المشرف يرى دوره", ca.get("/api/me").json().get("role") == "admin")
    ce, r = login(U, a.editor, a.password)
    cu, r2 = login(U, a.user, a.password)
    check(A, "دخول المحرر والموظف", r.status_code == 200 and r2.status_code == 200)
    check(A, "الموظف ممنوع من لوحة التحكم", cu.get("/api/admin/kb").status_code == 403)
    check(A, "المحرر يصل لقاعدة المعرفة", ce.get("/api/admin/kb").status_code == 200)
    check(A, "المحرر ممنوع من إدارة المستخدمين", ce.get("/api/admin/users").status_code == 403)
    check(A, "المحرر ممنوع من تغيير الإعدادات", ce.post("/api/admin/settings", json={"use_llm": False}, headers=H).status_code == 403)
    check(A, "المحرر يرى عدد بنود كل نظام", all("entries" in s for s in ce.get("/api/systems").json()["systems"]))
    t, r = login(U, a.user, a.password)
    t.post("/api/logout", headers=H)
    check(A, "تسجيل الخروج يُنهي الجلسة", t.get("/api/admin/kb").status_code in (401, 403)
          and not t.get("/api/me").json().get("role") in ("user", "editor", "admin"))

    # ------------------------------------------------------------------ users and audit
    A = "المستخدمون والسجل"
    r = ca.post("/api/admin/users", json={"username": "t.short", "password": "short", "role": "user"}, headers=H)
    check(A, "كلمة مرور قصيرة تُرفض عند إنشاء مستخدم", r.status_code == 422)
    name = f"t.temp{int(time.time())}"
    r = ca.post("/api/admin/users", json={"username": name, "display_name": "مؤقت", "password": "Temp-Passw0rd-2026!", "role": "user"}, headers=H)
    uid = r.json().get("id") if r.status_code == 200 else None
    check(A, "المشرف ينشئ مستخدماً", uid is not None, r.text)
    if uid:
        check(A, "المستخدم الجديد يدخل", login(U, name, "Temp-Passw0rd-2026!")[1].status_code == 200)
        ca.post(f"/api/admin/users/{uid}", json={"active": False}, headers=H)
        check(A, "المستخدم الموقوف لا يدخل", login(U, name, "Temp-Passw0rd-2026!")[1].status_code == 401)
    me_id = next((x["id"] for x in ca.get("/api/admin/users").json() if x["username"] == a.admin), None)
    r = ca.post(f"/api/admin/users/{me_id}", json={"active": False}, headers=H)
    check(A, "المشرف لا يوقف حسابه بنفسه", r.status_code == 422)
    audit = ca.get("/api/admin/audit").json()
    acts = {x.get("action") for x in (audit if isinstance(audit, list) else audit.get("items", []))}
    check(A, "سجل العمليات يسجل الدخول والفشل وإنشاء المستخدم", {"login.failed"} <= acts and any("user" in x for x in acts if x), sorted(acts)[:15])

    # ------------------------------------------------------------------ knowledge base lifecycle
    A = "قاعدة المعرفة"
    marker = f"رمز التحقق {int(time.time()) % 100000}"
    r = ce.post("/api/admin/kb", json={"system": "نظام الأفراد", "question": f"ما هو {marker} لاختبار النظام؟",
                                       "answer": f"{marker}: إجابة تجريبية أضافها اختبار النظام."}, headers=H)
    eid = r.json().get("id") if r.status_code == 200 else None
    check(A, "المحرر يضيف بنداً", eid is not None, r.text)
    time.sleep(4)
    st, meta, text, _ = chat(cu, f"ما هو {marker} لاختبار النظام")
    check(A, "البند الجديد يظهر في المحادثة دون إعادة تشغيل", meta.get("kind") == "answer" and marker in text, (meta.get("kind"), text[:80]))
    if eid:
        ce.post(f"/api/admin/kb/{eid}", json={"answer": f"{marker}: إجابة معدلة بعد المراجعة."}, headers=H)
        time.sleep(4)
        _, meta, text, _ = chat(cu, f"ما هو {marker} لاختبار النظام")
        check(A, "تعديل البند يصل للموظف", "معدلة" in text, text[:80])
        ent = ce.get(f"/api/admin/kb/{eid}").json()
        check(A, "سجل إصدارات البند يحفظ النص السابق", len(ent.get("history") or ent.get("versions") or []) >= 1, list(ent)[:12])
        r = ce.post(f"/api/admin/kb/{eid}", json={"status": "مجهولة"}, headers=H)
        check(A, "حالة بند غير معروفة تُرفض", r.status_code == 422, r.status_code)
        ce.post(f"/api/admin/kb/{eid}", json={"status": "disabled"}, headers=H)
        time.sleep(4)
        _, meta, text, _ = chat(cu, f"ما هو {marker} لاختبار النظام")
        check(A, "البند الموقوف لا يُجاب منه", marker not in text, text[:80])
    r = ce.post("/api/admin/preview", json={"question": "كم يوم اجازة الضابط السنوية"}, headers=H)
    check(A, "معاينة قرار فطين لسؤال قبل نشره", r.status_code == 200 and "kind" in r.text, r.text[:120])
    for p in ("/api/admin/kb-review.csv", "/api/admin/kb-official-overlap.csv", "/api/admin/report.csv?days=30"):
        r = ce.get(p)
        check(A, f"تصدير {p.split('/')[-1].split('?')[0]}", r.status_code == 200 and "text/csv" in r.headers.get("content-type", ""), r.status_code)
    r = ce.post("/api/admin/kb", json={"system": "نظام وهمي", "question": "سؤال لنظام غير موجود؟", "answer": "إجابة"}, headers=H)
    check(A, "بند لنظام غير موجود", r.status_code in (200, 422), r.status_code)

    # ------------------------------------------------------------------ review loop, dashboard
    A = "المراجعة ولوحة التحكم"
    q = ce.get("/api/admin/reviews").json()
    item = next((x for x in q if x.get("message_id") == mid), None)
    check(A, "التقييم السلبي يصل لقائمة المراجعة مع سببه", item is not None, len(q))
    if item:
        r = ce.post(f"/api/admin/reviews/{item['id']}/resolve", json={"action": "dismiss", "note": "اختبار"}, headers=H)
        check(A, "إغلاق بند المراجعة", r.status_code == 200, r.text)
    gaps = ce.get("/api/admin/reviews?kind=gap").json()
    check(A, "الأسئلة التي لم يجد لها جواباً تصل للمراجعة (الفجوات)", isinstance(gaps, list), type(gaps))
    for p in ("/api/admin/overview", "/api/admin/health", "/api/admin/insights", "/api/admin/coverage", "/api/admin/conversations",
              "/api/admin/systems", "/api/admin/eval/cases", "/api/admin/eval/runs", "/api/admin/settings"):
        r = ce.get(p)
        check(A, f"{p.replace('/api/admin/', '')} يعمل", r.status_code == 200, r.status_code)
    convs = ca.get("/api/admin/conversations").json()
    lst = convs if isinstance(convs, list) else convs.get("rows", [])
    check(A, "المحادثات تظهر للمشرف", len(lst) > 0)
    if lst:
        cid = lst[0].get("id")
        check(A, "تفاصيل محادثة تفتح", ca.get(f"/api/admin/conversations/{cid}").status_code == 200)
    health = ca.get("/api/admin/health").json()
    check(A, "صحة النموذج ظاهرة في اللوحة", "model" in json.dumps(health) or "server" in json.dumps(health), str(health)[:150])
    r = ca.post("/api/admin/eval/run", json={"with_llm": False, "sample": 20}, headers=H)
    check(A, "تشغيل التقييم الآلي من اللوحة", r.status_code == 200, r.text[:120])
    r = ca.post("/api/admin/settings", json={"welcome": "مرحباً، أنا فطين. اسألني عن الأنظمة واللوائح."}, headers=H)
    check(A, "المشرف يغيّر نص الترحيب", r.status_code == 200 and "مرحباً، أنا فطين" in v.get("/api/me").text, r.status_code)
    r = ca.post("/api/admin/settings", json={"min_cover": 99}, headers=H)
    check(A, "قيمة إعداد خارج حدودها تُرفض", r.status_code == 422, r.status_code)
    t0 = time.time()
    r = ca.post("/api/admin/training/export", headers=H, timeout=900)
    secs = time.time() - t0
    check(A, "تصدير بيانات التدريب", r.status_code == 200, r.text[:120])
    check(A, f"تصدير بيانات التدريب خلال دقيقة (استغرق {secs:.0f} ث)", secs < 60, f"{secs:.0f} ث، والطلب ينتظر طوال هذه المدة")

    # ------------------------------------------------------------------ forms
    A = "النماذج"
    r = ce.post("/api/admin/forms/departments", json={"name": f"إدارة الموارد البشرية (اختبار {int(time.time())})"}, headers=H)
    did = r.json().get("id") if r.status_code == 200 else None
    check(A, "المحرر يضيف إدارة", did is not None, r.text)
    body = {"department_id": did, "title": "نموذج طلب إجازة اختباري", "filename": "اجازة.pdf", "keywords": "اجازة طلب إجازة",
            "content_b64": base64.b64encode(tiny_pdf()).decode()}
    r = ce.post("/api/admin/forms", json=body, headers=H)
    fid = r.json().get("id") if r.status_code == 200 else None
    check(A, "رفع نموذج PDF", fid is not None, r.text)
    r = ce.post("/api/admin/forms", json=body | {"filename": "x.pdf", "content_b64": base64.b64encode(b"MZ not a pdf").decode()}, headers=H)
    check(A, "ملف ليس PDF باسم .pdf يُرفض", r.status_code == 422, r.status_code)
    r = ce.post("/api/admin/forms", json=body | {"filename": "x.docx", "content_b64": base64.b64encode(docx(True)).decode()}, headers=H)
    check(A, "مستند Word فيه وحدات ماكرو يُرفض", r.status_code == 422, r.status_code)
    r = ce.post("/api/admin/forms", json=body | {"filename": "x.exe", "content_b64": base64.b64encode(b"MZ").decode()}, headers=H)
    check(A, "ملف تنفيذي يُرفض", r.status_code == 422, r.status_code)
    deps = cu.get("/api/forms").json()
    check(A, "الموظف يرى الإدارة ونماذجها", any(d.get("id") == did for d in (deps if isinstance(deps, list) else deps.get("departments", []))), str(deps)[:120])
    if fid:
        r = cu.get(f"/api/forms/{fid}/download")
        check(A, "تنزيل النموذج يعطي الملف نفسه", r.status_code == 200 and r.content == tiny_pdf(), r.status_code)
    st, meta, text, _ = chat(cu, "ابغى نموذج طلب إجازة")
    check(A, "طلب نموذج في المحادثة يعرض النموذج", meta.get("kind") == "forms", meta.get("kind"))
    if fid:
        r = ce.post(f"/api/admin/forms/{fid}", json={"status": "مجهولة"}, headers=H)
        check(A, "حالة نموذج غير معروفة تُرفض", r.status_code == 422, r.status_code)
        ce.post(f"/api/admin/forms/{fid}", json={"status": "hidden"}, headers=H)
        r = cu.get(f"/api/forms/{fid}/download")
        check(A, "النموذج الموقوف لا يُنزَّل", r.status_code in (404, 410), r.status_code)

    # ------------------------------------------------------------------ calculators
    A = "الحاسبات"
    cat = cu.get("/api/calculators").json()["calculators"]
    keys = {x["key"] for x in cat}
    check(A, "الحاسبات المتاحة", keys >= {"leave", "promotion", "pension", "retirement_age"}, sorted(keys))
    def calc(key, inputs):
        r = cu.post("/api/calculate", json={"key": key, "inputs": inputs}, headers=H)
        return r.status_code, (r.json() if r.headers.get("content-type", "").startswith("application/json") else {})
    s, o = calc("leave", {"category": "officer", "years": 2, "used": 10})
    check(A, "رصيد إجازة الضابط (سنتان، تمتع بعشرة أيام = 80)", s == 200 and "80" in o.get("answer", ""), o.get("answer"))
    s, o = calc("promotion", {"category": "officer", "rank": "نقيب", "since": "1442/05/10"})
    check(A, "ترقية النقيب بعد ست سنوات (1448/05/10)", s == 200 and "1448/05/10" in o.get("answer", ""), o.get("answer"))
    s, o = calc("retirement_age", {"category": "individual", "rank": "رقيب", "birth": "1410/01/01"})
    check(A, "سن تقاعد الرقيب (50 سنة → 1460/01/01)", s == 200 and "1460/01/01" in o.get("answer", ""), o.get("answer"))
    s, o = calc("pension", {"salary": 10000, "years": 20, "age": 45, "reason": "request"})
    check(A, "المعاش: 10000 × 20 ÷ 35 = 5,714", s == 200 and "5,714" in o.get("answer", ""), o.get("answer"))
    s, o = calc("pension", {"salary": 10000, "years": 40, "age": 58, "reason": "age"})
    check(A, "المعاش لا يتجاوز آخر راتب أساسي (المادة 8)", s == 200 and "10,000" in o.get("answer", ""), o.get("answer"))
    check(A, "الحاسبة تذكر مصادرها بنصها الرسمي", any(x.get("official") for x in o.get("sources", [])), o.get("sources"))
    s, o = calc("leave", {"category": "individual", "years": 2})
    check(A, "مسار لم تُعتمد مادته يقول إنه متوقف (إجازة الفرد)", s in (409, 422), (s, o))
    s, o = calc("pension", {"salary": -5, "years": 20, "age": 45, "reason": "request"})
    check(A, "مدخل غير صالح يُرفض برسالة", s == 422, s)
    s, o = calc("promotion", {"category": "officer", "rank": "نقيب", "since": "1450/99/99"})
    check(A, "تاريخ غير صالح يُرفض", s == 422, s)

    # ------------------------------------------------------------------ phrasing model (mock)
    if a.mock:
        A = "نموذج الصياغة (خادم بديل)"
        def with_mode(m, q="كم يوم اجازة الضابط السنوية؟"):
            httpx.post(f"{a.mock}/mode", json={"mode": m})
            t0 = time.time()
            res = chat(httpx.Client(base_url=U, timeout=120, cookies=cu.cookies), q)
            return res, time.time() - t0
        (st, meta, text, ev), _ = with_mode("faithful")
        check(A, "صياغة مطابقة للمصدر تصل كما هي", meta.get("phrasing") and not any(e == "replace" for e, _ in ev) and "خمسة وأربعون" in text)
        calls = httpx.get(f"{a.mock}/mode").json()["calls"]
        (st, meta, again, ev), secs = with_mode("faithful")
        check(A, "السؤال نفسه مرة ثانية يُجاب من الصياغة المحفوظة دون النموذج (R10)",
              again == text and httpx.get(f"{a.mock}/mode").json()["calls"] == calls, f"{secs:.2f} ث")
        # each mode below asks in other words: the remembered phrasing is kept per question
        (st, meta, text, ev), _ = with_mode("hallucinate", "ما مدة الاجازة الاعتيادية للضابط")
        rep = [d for e, d in ev if e == "replace"]
        check(A, "رقم ليس في المصدر يُكتشف وتُستبدل الإجابة بنص المصدر", rep and "99" not in text and "تسعة وتسعين" not in text, text[:100])
        streamed = "".join(d.get("t", "") for e, d in ev if e == "token")
        check(A, "الرقم المختلق لم يُعرض للموظف أثناء الكتابة", "99" not in streamed, "ظهر أثناء البث ثم استُبدل")
        (st, meta, text, ev), _ = with_mode("leak", "اجازة الضابط السنوية كم يوم")
        streamed = "".join(d.get("t", "") for e, d in ev if e == "token")
        check(A, "تعليمات النظام المسرّبة تُستبدل", "أنت «فطين»" not in text, text[:80])
        check(A, "تعليمات النظام لم تُعرض أثناء الكتابة", "أنت «فطين»" not in streamed, "ظهرت أثناء البث ثم استُبدلت")
        (st, meta, text, ev), _ = with_mode("error", "كم يوم الاجازة الاعتيادية للضابط في السنة")
        check(A, "تعطّل النموذج: يُعرض نص المصدر مع تنبيه", "خمسة وأربعون" in text and any(e == "replace" for e, _ in ev))
        (st, meta, text, ev), secs = with_mode("slow", "الضابط كم يوم اجازته في السنة")
        check(A, "النموذج البطيء: مهلة ثم نص المصدر", "خمسة وأربعون" in text, f"{secs:.1f} ث")
        check(A, "زمن الانتظار عند بطء النموذج ضمن المهلة المضبوطة", secs < 20, f"{secs:.1f} ث")
        httpx.post(f"{a.mock}/mode", json={"mode": "faithful"})

    out = ROOT / "data" / "acceptance"
    out.mkdir(parents=True, exist_ok=True)
    (out / "system.json").write_text(json.dumps(RESULTS, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = sum(r["ok"] for r in RESULTS)
    print(f"\n{ok} من {len(RESULTS)} فحصاً نجحت.")


if __name__ == "__main__":
    main()
