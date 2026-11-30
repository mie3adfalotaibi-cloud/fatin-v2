"""Forms: editors add departments and forms from the dashboard; employees open «النماذج» or ask for a form in the chat
and download it. Only safe document files are accepted."""
import base64
import io
import zipfile

import pytest

from fatin.forms import FormError, check_file, mentions_forms
from tests.conftest import make_engine
from tests.helpers import H, ask, client, login

PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"


def docx(extra: dict | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document/>")
        for name, body in (extra or {}).items():
            z.writestr(name, body)
    return buf.getvalue()


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def test_only_safe_documents_are_accepted():
    assert check_file("a.pdf", PDF) == "pdf"
    assert check_file("نموذج.DOCX", docx()) == "docx"
    bad = [("a.exe", b"MZ..."), ("a.pdf", b"not a pdf"), ("a.pdf", PDF + b"/JavaScript (app.alert(1))"),
           ("a.docx", b"%PDF-1.4"), ("a.docx", docx({"word/vbaProject.bin": "x"})), ("a.docx", docx({"word/embeddings/o.bin": "x"})),
           ("a.pdf", b""), ("a.html", b"<script>")]
    for name, data in bad:
        with pytest.raises(FormError):
            check_file(name, data)
    with pytest.raises(FormError):
        check_file("big.pdf", PDF + b"0" * (10 * 1024 * 1024))


def test_what_counts_as_asking_for_a_form():
    assert mentions_forms("النماذج") == (True, True)
    assert mentions_forms("ابغى نموذج تقييم المخاطر") == (True, True)
    assert mentions_forms("وين استمارة طلب الإجازة") == (True, True)
    assert mentions_forms("كم مدة الإجازة الاعتيادية للضابط؟") == (False, False)
    assert mentions_forms("نموذج الافراج ينطبع الكتروني؟") == (True, False)      # a question about a form, from the bank
    named, asking = mentions_forms("ما النموذج المعتمد لتقارير الكفاءة في نظام خدمة الضباط وما مدته")
    assert named and not asking


def _setup(store):
    eng = make_engine(store)
    staff = login(client(eng), store, "editor-f", "editor")
    cyber = staff.post("/api/admin/forms/departments", json={"name": "إدارة الأمن السيبراني"}, headers=H).json()["id"]
    risk = staff.post("/api/admin/forms/departments", json={"name": "إدارة المخاطر"}, headers=H).json()["id"]
    empty = staff.post("/api/admin/forms/departments", json={"name": "إدارة بلا نماذج"}, headers=H).json()["id"]
    f1 = staff.post("/api/admin/forms", json={"department_id": risk, "title": "نموذج تقييم المخاطر", "description": "يُرفع لإدارة المخاطر كل ربع سنة",
                                               "keywords": "مخاطر، تقييم، خطة معالجة", "filename": "risk.pdf", "content_b64": b64(PDF)}, headers=H)
    assert f1.status_code == 200, f1.text
    f2 = staff.post("/api/admin/forms", json={"department_id": cyber, "title": "نموذج طلب صلاحية دخول", "keywords": "صلاحية، حساب، دخول",
                                               "filename": "access.docx", "content_b64": b64(docx())}, headers=H).json()["id"]
    f3 = staff.post("/api/admin/forms", json={"department_id": cyber, "title": "نموذج الإبلاغ عن حادثة سيبرانية", "keywords": "حادثة، اختراق، بلاغ",
                                               "filename": "incident.pdf", "content_b64": b64(PDF)}, headers=H).json()["id"]
    return eng, staff, {"cyber": cyber, "risk": risk, "empty": empty, "risk_form": f1.json()["id"], "access": f2, "incident": f3}


def test_editor_adds_and_employee_browses_and_downloads(store):
    eng, staff, ids = _setup(store)
    emp = login(client(eng), store, "emp-f")
    deps = emp.get("/api/forms").json()["departments"]
    assert [d["name"] for d in deps] == ["إدارة الأمن السيبراني", "إدارة المخاطر"]        # a department with no form is not shown
    assert deps[0]["forms"] == 2
    listed = emp.get(f"/api/forms/department/{ids['cyber']}").json()
    assert {f["title"] for f in listed["forms"]} == {"نموذج طلب صلاحية دخول", "نموذج الإبلاغ عن حادثة سيبرانية"}
    assert "content" not in listed["forms"][0] and "sha256" not in listed["forms"][0]
    r = emp.get(listed["forms"][0]["url"])
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("attachment")
    assert r.headers["x-content-type-options"] == "nosniff"
    admin_view = staff.get("/api/admin/forms").json()
    assert sum(f["downloads"] for f in admin_view["forms"]) == 1
    # employees cannot manage forms
    assert emp.post("/api/admin/forms/departments", json={"name": "س"}, headers=H).status_code == 403
    assert emp.get("/api/admin/forms").status_code == 403


def test_hidden_forms_and_departments_are_not_served(store):
    eng, staff, ids = _setup(store)
    emp = login(client(eng), store, "emp-h")
    staff.post(f"/api/admin/forms/{ids['risk_form']}", json={"status": "hidden"}, headers=H)
    assert emp.get(f"/api/forms/{ids['risk_form']}/download").status_code == 404
    assert [d["name"] for d in emp.get("/api/forms").json()["departments"]] == ["إدارة الأمن السيبراني"]
    staff.post(f"/api/admin/forms/departments/{ids['cyber']}", json={"active": False}, headers=H)
    assert emp.get("/api/forms").json()["departments"] == []
    assert emp.get(f"/api/forms/{ids['access']}/download").status_code == 404
    assert staff.get(f"/api/admin/forms/{ids['access']}/download").status_code == 200       # the editor still can


def test_replacing_the_file_raises_the_version_and_bad_uploads_are_refused(store):
    eng, staff, ids = _setup(store)
    r = staff.post(f"/api/admin/forms/{ids['access']}", json={"filename": "v2.pdf", "content_b64": b64(PDF)}, headers=H)
    assert r.status_code == 200
    f = next(x for x in staff.get("/api/admin/forms").json()["forms"] if x["id"] == ids["access"])
    assert f["version"] == 2 and f["ext"] == "pdf"
    bad = staff.post("/api/admin/forms", json={"department_id": ids["risk"], "title": "ملف خطر", "filename": "x.docx",
                                                "content_b64": b64(docx({"word/vbaProject.bin": "x"}))}, headers=H)
    assert bad.status_code == 422 and "ماكرو" in bad.json()["detail"]
    dup = staff.post("/api/admin/forms/departments", json={"name": "إدارة المخاطر"}, headers=H)
    assert dup.status_code == 422


def test_in_the_chat(store):
    eng, staff, ids = _setup(store)
    emp = login(client(eng), store, "emp-c")
    a = ask(emp, "النماذج")["meta"]
    assert a["kind"] == "forms" and [d["name"] for d in a["departments"]] == ["إدارة الأمن السيبراني", "إدارة المخاطر"]
    a = ask(emp, "ابغى نموذج تقييم المخاطر")["meta"]
    assert a["kind"] == "forms" and a["forms"][0]["title"] == "نموذج تقييم المخاطر" and a["forms"][0]["url"].endswith("/download")
    a = ask(emp, "عطني نموذج بلاغ الاختراق")["meta"]
    assert a["kind"] == "forms" and a["forms"][0]["title"] == "نموذج الإبلاغ عن حادثة سيبرانية"
    a = ask(emp, "نماذج إدارة الأمن السيبراني")["meta"]
    assert a["kind"] == "forms" and len(a["forms"]) == 2
    a = ask(emp, "ابي نموذج اجازة الامومة")["meta"]
    assert a["kind"] == "forms" and not a["forms"] and a["departments"] and "لم أجد" in a["text"]
    # a regulation question is still answered from the regulations
    assert ask(emp, "كم مدة الإجازة الاعتيادية للضابط؟")["meta"]["kind"] == "answer"
    # an emergency still comes first
    assert ask(emp, "فيه حريق الحين ابي نموذج")["meta"]["intent"] == "emergency"


def test_chat_says_so_when_no_forms_were_added(store):
    eng = make_engine(store)
    emp = login(client(eng), store, "emp-n")
    a = ask(emp, "ابغى نموذج تقييم المخاطر")["meta"]
    assert a["kind"] == "forms" and "لم تُضف نماذج" in a["text"]
    assert emp.get("/api/forms").json()["departments"] == []
