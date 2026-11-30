"""Forms employees can download, grouped by the department that owns them.

Editors add departments and forms from the dashboard (name, department, description, the words employees look for
it by, and the file). In the chat the employee opens «النماذج», picks a department and downloads, or simply asks
(«أبغى نموذج تقييم المخاطر») and Fatin lists the forms that match. Fatin hands the file over as uploaded: it never
writes or changes a form.

Files are kept in the database, so every server behind the load balancer serves the same file. Only document types
are accepted, checked by their content and not only their name; files that carry macros, scripts or embedded files
are refused.
"""
import base64
import hashlib
import io
import re
import time
import zipfile

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .storage import rank
from .textnorm import norm

MAX_BYTES = 10 * 1024 * 1024
MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "doc": "application/msword",
    "xls": "application/vnd.ms-excel",
}
KIND = {"pdf": "PDF", "docx": "Word", "doc": "Word", "xlsx": "Excel", "xls": "Excel", "pptx": "PowerPoint"}
_OOXML_MAIN = {"docx": "word/", "xlsx": "xl/", "pptx": "ppt/"}
_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


class FormError(ValueError):
    """Shown to the editor as is."""


def check_file(filename: str, data: bytes) -> str:
    """The file's type (its extension) once its content is confirmed to be that type and safe to hand out."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in MIME:
        raise FormError("نوع الملف غير مقبول. المقبول: PDF وWord وExcel وPowerPoint")
    if not data:
        raise FormError("الملف فارغ")
    if len(data) > MAX_BYTES:
        raise FormError("حجم الملف أكبر من 10 ميغابايت")
    if ext == "pdf":
        if not data.startswith(b"%PDF-"):
            raise FormError("الملف ليس PDF صحيحاً")
        if re.search(rb"/(?:JavaScript|JS|Launch|EmbeddedFile|RichMedia)\b", data):
            raise FormError("ملف PDF يحتوي على برمجة أو ملفات مضمّنة، ولا يُقبل. احفظه PDF عادياً وأعد رفعه")
    elif ext in _OOXML_MAIN:
        try:
            names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        except zipfile.BadZipFile:
            raise FormError(f"الملف ليس ملف {KIND[ext]} صحيحاً") from None
        if "[Content_Types].xml" not in names or not any(n.startswith(_OOXML_MAIN[ext]) for n in names):
            raise FormError(f"الملف ليس ملف {KIND[ext]} صحيحاً")
        if any(k in n.lower() for n in names for k in ("vbaproject", "activex", "embeddings/", "oleobject")):
            raise FormError("الملف يحتوي على وحدات ماكرو أو كائنات مضمّنة، ولا يُقبل")
    else:  # doc, xls: the old binary formats
        if not data.startswith(_OLE):
            raise FormError(f"الملف ليس ملف {KIND[ext]} صحيحاً")
        if "_VBA_PROJECT".encode("utf-16-le") in data or "Macros".encode("utf-16-le") in data:
            raise FormError("الملف يحتوي على وحدات ماكرو، ولا يُقبل")
    return ext


def _clean(s: str | None, n: int) -> str:
    return " ".join((s or "").split())[:n]


def _safe_name(title: str, ext: str) -> str:
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", title).strip(" .") or "نموذج"
    return f"{base[:120]}.{ext}"


# ------------------------------------------------------------------ storage
class Forms:
    def __init__(self, store):
        self.store = store

    # departments
    def departments(self, with_hidden: bool = False) -> list[dict]:
        """Departments in order, with how many forms each shows to employees."""
        with self.store.conn() as c:
            rows = c.all("SELECT d.id, d.name, d.position, d.active, "
                         "(SELECT COUNT(*) FROM forms f WHERE f.department_id=d.id AND f.status='active') AS forms "
                         "FROM form_departments d ORDER BY d.position, d.name")
        return rows if with_hidden else [r for r in rows if r["active"] and r["forms"]]

    def add_department(self, name: str, by: int) -> int:
        name = _clean(name, 200)
        if len(name) < 2:
            raise FormError("اكتب اسم الإدارة")
        with self.store.conn() as c:
            if c.val("SELECT 1 FROM form_departments WHERE name=:n", n=name):
                raise FormError("توجد إدارة بهذا الاسم")
            pos = c.val("SELECT COALESCE(MAX(position),0)+1 FROM form_departments")
            did = c.val("INSERT INTO form_departments(name,position,active,created) VALUES (:n,:p,1,:t) RETURNING id",
                        n=name, p=pos, t=time.time())
        self.store.audit(by, "forms.department_add", {"id": did, "name": name})
        return did

    def update_department(self, did: int, by: int, name: str | None = None, position: int | None = None,
                          active: bool | None = None):
        with self.store.conn() as c:
            if not c.val("SELECT 1 FROM form_departments WHERE id=:i", i=did):
                raise FormError("الإدارة غير موجودة")
            if name is not None:
                name = _clean(name, 200)
                if len(name) < 2:
                    raise FormError("اكتب اسم الإدارة")
                if c.val("SELECT 1 FROM form_departments WHERE name=:n AND id<>:i", n=name, i=did):
                    raise FormError("توجد إدارة بهذا الاسم")
                c.x("UPDATE form_departments SET name=:n WHERE id=:i", n=name, i=did)
            if position is not None:
                c.x("UPDATE form_departments SET position=:p WHERE id=:i", p=int(position), i=did)
            if active is not None:
                c.x("UPDATE form_departments SET active=:a WHERE id=:i", a=1 if active else 0, i=did)
        self.store.audit(by, "forms.department_update", {"id": did, "name": name, "position": position, "active": active})

    # forms
    _COLS = ("f.id, f.department_id, d.name AS department, f.title, f.description, f.keywords, f.filename, f.ext, "
             "f.size, f.status, f.version, f.updated")

    def items(self, department_id: int | None = None, with_hidden: bool = False) -> list[dict]:
        where, p = [], {}
        if department_id is not None:
            where.append("f.department_id=:d"); p["d"] = department_id
        if not with_hidden:
            where.append("f.status='active' AND d.active=1")
        cond = ("WHERE " + " AND ".join(where)) if where else ""
        sql = f"SELECT {self._COLS} FROM forms f JOIN form_departments d ON d.id=f.department_id {cond} ORDER BY d.position, d.name, f.title"  # nosec B608
        with self.store.conn() as c:
            rows = c.all(sql, **p)
            if with_hidden:
                counts = {r["form_id"]: r["n"] for r in c.all("SELECT form_id, COUNT(*) AS n FROM form_downloads GROUP BY form_id")}
                for r in rows:
                    r["downloads"] = counts.get(r["id"], 0)
        for r in rows:
            r["kind"] = KIND.get(r["ext"], r["ext"].upper())
        return rows

    def add(self, by: int, department_id: int, title: str, filename: str, data: bytes,
            description: str = "", keywords: str = "") -> int:
        title = _clean(title, 200)
        if len(title) < 2:
            raise FormError("اكتب اسم النموذج")
        ext = check_file(filename, data)
        now = time.time()
        with self.store.conn() as c:
            if not c.val("SELECT 1 FROM form_departments WHERE id=:i", i=department_id):
                raise FormError("اختر الإدارة")
            fid = c.val("INSERT INTO forms(department_id,title,description,keywords,filename,ext,size,sha256,content,status,version,"
                        "created,updated,updated_by) VALUES (:d,:t,:ds,:k,:fn,:e,:s,:h,:c,'active',1,:n,:n,:b) RETURNING id",
                        d=department_id, t=title, ds=_clean(description, 1000), k=_clean(keywords, 500),
                        fn=_safe_name(title, ext), e=ext, s=len(data), h=hashlib.sha256(data).hexdigest(), c=data, n=now, b=by)
        self.store.audit(by, "forms.add", {"id": fid, "title": title, "department_id": department_id, "size": len(data)})
        return fid

    def update(self, fid: int, by: int, title: str | None = None, department_id: int | None = None,
               description: str | None = None, keywords: str | None = None, status: str | None = None,
               filename: str | None = None, data: bytes | None = None):
        with self.store.conn() as c:
            old = c.one("SELECT title, ext FROM forms WHERE id=:i", i=fid)
            if not old:
                raise FormError("النموذج غير موجود")
            sets, p = [], {"i": fid}
            if title is not None:
                title = _clean(title, 200)
                if len(title) < 2:
                    raise FormError("اكتب اسم النموذج")
                sets.append("title=:t"); p["t"] = title
            if department_id is not None:
                if not c.val("SELECT 1 FROM form_departments WHERE id=:d", d=department_id):
                    raise FormError("اختر الإدارة")
                sets.append("department_id=:d"); p["d"] = department_id
            if description is not None:
                sets.append("description=:ds"); p["ds"] = _clean(description, 1000)
            if keywords is not None:
                sets.append("keywords=:k"); p["k"] = _clean(keywords, 500)
            if status is not None:
                if status not in ("active", "hidden"):
                    raise FormError("حالة غير صالحة")
                sets.append("status=:st"); p["st"] = status
            ext = old["ext"]
            if data is not None:
                ext = check_file(filename or f"x.{ext}", data)
                sets += ["ext=:e", "size=:s", "sha256=:h", "content=:c", "version=version+1"]
                p.update(e=ext, s=len(data), h=hashlib.sha256(data).hexdigest(), c=data)
            if title is not None or data is not None:
                sets.append("filename=:fn"); p["fn"] = _safe_name(title or old["title"], ext)
            if not sets:
                return
            sets += ["updated=:n", "updated_by=:b"]; p.update(n=time.time(), b=by)
            c.x(f"UPDATE forms SET {', '.join(sets)} WHERE id=:i", **p)  # nosec B608
        self.store.audit(by, "forms.update", {"id": fid, "fields": [s.split("=")[0] for s in sets if s.split("=")[0] not in
                                                                    ("updated", "updated_by", "content")]})

    def file(self, fid: int) -> dict | None:
        """The file of a form employees can see (active form in an active department)."""
        with self.store.conn() as c:
            return c.one("SELECT f.filename, f.ext, f.content, f.sha256 FROM forms f JOIN form_departments d ON d.id=f.department_id "
                         "WHERE f.id=:i AND f.status='active' AND d.active=1", i=fid)

    def file_any(self, fid: int) -> dict | None:
        with self.store.conn() as c:
            return c.one("SELECT filename, ext, content, sha256 FROM forms WHERE id=:i", i=fid)

    def record_download(self, fid: int, user_id: int):
        with self.store.conn() as c:
            c.x("INSERT INTO form_downloads(form_id,user_id,created) VALUES (:f,:u,:t)", f=fid, u=user_id, t=time.time())

    # ------------------------------------------------------------------ in the chat
    def search(self, text: str, limit: int = 6) -> tuple[dict | None, list[dict]]:
        """The department named in the text (if any) and the forms that match its words, best first."""
        words = [w for w in _words(text) if w not in _ASK]
        if not words:
            return None, []
        deps = self.departments()
        dep = None
        for d in deps:
            dw = set(_words(d["name"])) - _GENERIC_DEP
            if dw and dw <= set(words):
                dep = d
                break
        forms = self.items()
        scored = []
        for f in forms:
            title, keys = set(_words(f["title"])), set(_words(f["keywords"] or ""))
            body = set(_words(f["description"] or "")) | set(_words(f["department"]))
            s = 0.0
            for w in words:
                if w in title or w in keys:
                    s += 2
                elif w in body:
                    s += 1
            if dep and f["department_id"] == dep["id"]:
                s += 1
            need = 2 if len(words) > 1 else 1.5
            if s >= need:
                scored.append((s, f))
        scored.sort(key=lambda x: -x[0])
        return dep, [f for _, f in scored[:limit]]


_FORM_WORD = re.compile(r"(?:^|\s)(?:ال|لل|ب|و)?(?:نموذج|نماذج|نموذجا|استماره|استمارات|فورم|فورمات)(?:\s|$)")
_ASK_VERB = re.compile(r"(?:^|\s)(?:ابي|ابغي|ابغا|ابا|اريد|احتاج|عطني|اعطني|ارسل|ارسلي|جيب|طلع|حمل|تحميل|نزل|وين|اين|فين|ودي|ممكن)(?:\s|$)")
_ASK = {"نموذج", "نماذج", "النموذج", "النماذج", "نموذجا", "استماره", "استمارات", "فورم", "فورمات", "ابي", "ابغي", "ابغا", "ابا",
        "اريد", "احتاج", "عطني", "اعطني", "ارسل", "لي", "جيب", "طلع", "حمل", "تحميل", "نزل", "وين", "اين", "فين", "ودي", "ممكن",
        "الحصول", "علي", "في", "من", "عن", "خاص", "خاصه", "الخاص", "الخاصه", "حق", "تبع", "لو", "سمحت", "يا", "فطين", "ابحث", "اعرض",
        "هل", "يوجد", "فيه", "عندكم", "عندك", "ما", "هي", "هو", "وش", "ايش", "او", "و", "ب", "ل", "الي", "اللي", "التي", "الذي", "كل"}
_GENERIC_DEP = {"اداره", "الاداره", "قسم", "شعبه", "العامه", "عامه", "اداره عامه"}


def _words(s: str) -> list[str]:
    out = []
    for w in re.findall(r"[\w]+", norm(s or "").lower()):
        if len(w) > 3 and w.startswith("ال"):
            w = w[2:]
        if len(w) > 3 and w.startswith(("وال", "بال", "لل")):
            w = w[3:] if w.startswith(("وال", "بال")) else w[2:]
        out.append(w)
    return out


def mentions_forms(text: str) -> tuple[bool, bool]:
    """(the message mentions a form, it asks for one). Asking means a request verb («أبغى»، «عطني»، «وين») or a message
    that is nothing but the word itself («النماذج»); «نموذج الإفراج ينطبع إلكتروني؟» names a form but asks about it."""
    n = norm(text)
    named = bool(_FORM_WORD.search(n))
    bare = not [w for w in _words(n) if w not in _ASK]
    return named, named and (bool(_ASK_VERB.search(n)) or bare)


def public(f: dict) -> dict:
    return {"id": f["id"], "title": f["title"], "description": f.get("description") or "", "department": f["department"],
            "kind": f["kind"], "size": f["size"], "updated": f["updated"], "url": f"/api/forms/{f['id']}/download"}


def chat_reply(forms: "Forms", text: str) -> dict | None:
    """What Fatin says to a message about forms, or None when it is not one (a regulation question that only
    mentions the word, or no forms have been added yet)."""
    named, asking = mentions_forms(text)
    if not named:
        return None
    deps = forms.departments()
    if not deps:
        if not asking:
            return None
        return {"text": "لم تُضف نماذج إلى فطين بعد. اطلب النموذج من الإدارة المختصة.", "departments": [], "forms": []}
    dep, found = forms.search(text)
    deps_out = [{"id": d["id"], "name": d["name"], "forms": d["forms"]} for d in deps]
    if found:
        lead = f"وجدت {'هذا النموذج' if len(found) == 1 else 'هذه النماذج'}"
        lead += f" في {dep['name']}:" if dep and all(f["department_id"] == dep["id"] for f in found) else ":"
        return {"text": lead, "forms": [public(f) for f in found], "departments": []}
    if dep:
        items = forms.items(dep["id"])
        return {"text": f"نماذج {dep['name']}:", "forms": [public(f) for f in items], "departments": []}
    if not asking:
        return None
    rest = [w for w in _words(text) if w not in _ASK]
    lead = "لم أجد نموذجاً بهذا الاسم. اختر الإدارة لترى نماذجها:" if rest else "اختر الإدارة لترى نماذجها:"
    return {"text": lead, "departments": deps_out, "forms": []}


# ------------------------------------------------------------------ HTTP
class DepartmentIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    position: int | None = None
    active: bool | None = None


class FormIn(BaseModel):
    department_id: int | None = None
    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    keywords: str | None = Field(default=None, max_length=500)
    status: str | None = Field(default=None, max_length=16)
    filename: str | None = Field(default=None, max_length=200)
    content_b64: str | None = Field(default=None, max_length=14_500_000)   # 10 MB as base64


def _decode(b64: str) -> bytes:
    try:
        return base64.b64decode(b64, validate=True)
    except (ValueError, TypeError):
        raise FormError("تعذّرت قراءة الملف المرفوع") from None


def _download(f: dict) -> Response:
    name = f["filename"]
    ascii_name = f"form.{f['ext']}"
    from urllib.parse import quote
    return Response(f["content"], media_type=MIME.get(f["ext"], "application/octet-stream"), headers={
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}",
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store", "ETag": f['sha256'][:32]})


def make_forms_router(engine, current_user) -> APIRouter:
    forms = Forms(engine.store)
    r = APIRouter()

    def editor(u=Depends(current_user)):
        if rank(u["role"]) < rank("editor"):
            raise HTTPException(403, "هذه الصفحة للمحررين والمشرفين فقط")
        return u

    def run(fn):
        try:
            return fn()
        except FormError as exc:
            raise HTTPException(422, str(exc)) from None

    # employees
    @r.get("/api/forms")
    def departments(u=Depends(current_user)):
        return {"departments": [{"id": d["id"], "name": d["name"], "forms": d["forms"]} for d in forms.departments()]}

    @r.get("/api/forms/department/{did}")
    def department_forms(did: int, u=Depends(current_user)):
        dep = next((d for d in forms.departments() if d["id"] == did), None)
        if not dep:
            raise HTTPException(404, "لا توجد نماذج لهذه الإدارة")
        return {"department": {"id": dep["id"], "name": dep["name"]}, "forms": [public(f) for f in forms.items(did)]}

    @r.get("/api/forms/{fid}/download")
    def download(fid: int, u=Depends(current_user)):
        f = forms.file(fid)
        if not f:
            raise HTTPException(404, "النموذج غير متاح")
        forms.record_download(fid, u["id"])
        return _download(f)

    # dashboard
    @r.get("/api/admin/forms")
    def admin_list(u=Depends(editor)):
        return {"departments": forms.departments(with_hidden=True), "forms": forms.items(with_hidden=True)}

    @r.post("/api/admin/forms/departments")
    def admin_add_department(body: DepartmentIn, u=Depends(editor)):
        return {"id": run(lambda: forms.add_department(body.name or "", u["id"]))}

    @r.post("/api/admin/forms/departments/{did}")
    def admin_update_department(did: int, body: DepartmentIn, u=Depends(editor)):
        run(lambda: forms.update_department(did, u["id"], body.name, body.position, body.active))
        return {"ok": True}

    @r.post("/api/admin/forms")
    def admin_add(body: FormIn, u=Depends(editor)):
        if body.department_id is None or not body.content_b64 or not body.filename:
            raise HTTPException(422, "اختر الإدارة وأرفق الملف")
        return {"id": run(lambda: forms.add(u["id"], body.department_id, body.title or "", body.filename,
                                            _decode(body.content_b64), body.description or "", body.keywords or ""))}

    @r.post("/api/admin/forms/{fid}")
    def admin_update(fid: int, body: FormIn, u=Depends(editor)):
        data = _decode(body.content_b64) if body.content_b64 else None
        run(lambda: forms.update(fid, u["id"], body.title, body.department_id, body.description, body.keywords,
                                 body.status, body.filename, data))
        return {"ok": True}

    @r.get("/api/admin/forms/{fid}/download")
    def admin_download(fid: int, u=Depends(editor)):
        f = forms.file_any(fid)
        if not f:
            raise HTTPException(404, "النموذج غير موجود")
        return _download(f)

    return r
