"""UI check: the employee chat, the dashboard and the portal widget in a real browser (Chromium via Playwright).

    python scripts/testkit/ui_check.py --url http://127.0.0.1:8000 --admin t.admin --password '...' [--axe path/to/axe.min.js]

Takes screenshots into data/acceptance/ui/ and writes data/acceptance/ui.json. With --axe it also runs the axe-core
accessibility rules on each page (WCAG 2.1 A and AA).
"""
import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent.parent
OUT = ROOT / "data" / "acceptance" / "ui"
RESULTS = []


def check(area, name, ok, detail=""):
    RESULTS.append({"area": area, "check": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("✓" if ok else "✗"), f"[{area}] {name}", ("" if ok else f" — {detail}"))


def axe(page, axe_js, area, label):
    if not axe_js:
        return
    page.evaluate(Path(axe_js).read_text(encoding="utf-8"))      # through the browser's devtools: the page's CSP still holds
    res = page.evaluate("""async () => { const r = await axe.run(document, {runOnly: {type: 'tag', values: ['wcag2a','wcag2aa','wcag21a','wcag21aa']}});
        return r.violations.map(v => ({id: v.id, impact: v.impact, n: v.nodes.length, help: v.help,
                                       where: v.nodes.slice(0, 3).map(x => x.target.join(' ') + ' ' + (x.any[0] ? x.any[0].message : ''))})); }""")
    serious = [v for v in res if v["impact"] in ("serious", "critical")]
    check(area, f"إمكانية الوصول ({label}): لا مخالفات جسيمة", not serious, res)


def ask(page, q):
    page.fill("#q", q)
    page.press("#q", "Enter")
    page.wait_for_function("() => !document.querySelector('.answer.streaming') && document.querySelectorAll('.bubble').length > 0",
                           timeout=60000)
    page.wait_for_timeout(800)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--admin", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--axe")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch()
        dialogs = []

        # ------------------------------------------------------------ employee chat, desktop
        A = "صفحة الموظف"
        ctx = b.new_context(viewport={"width": 1280, "height": 860}, locale="ar-SA")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        page.goto(a.url + "/")
        page.wait_for_selector(".welcome", timeout=20000)
        check(A, "الصفحة تفتح بالترحيب", page.is_visible(".welcome"))
        check(A, "اتجاه الصفحة من اليمين لليسار", page.evaluate("document.documentElement.dir") == "rtl")
        page.screenshot(path=str(OUT / "01-welcome.png"))
        axe(page, a.axe, A, "الترحيب")
        ask(page, "كم يوم اجازة الضابط السنوية؟")
        ans = page.locator(".answer").last.inner_text()
        check(A, "السؤال يُجاب في فقاعة", "خمسة وأربعون" in ans or "45" in ans, ans[:120])
        check(A, "بطاقة المصدر تظهر تحت الإجابة", page.locator(".srccard").count() >= 1)
        page.screenshot(path=str(OUT / "02-answer.png"))
        page.locator(".srccard").last.click()
        page.wait_for_selector("#sheet:not([hidden])", timeout=10000)
        sheet = page.inner_text("#sheet-text")
        check(A, "نص المادة الرسمي يفتح في نافذة", "خمسة وأربعون" in sheet, sheet[:80])
        page.screenshot(path=str(OUT / "03-source-sheet.png"))
        axe(page, a.axe, A, "نافذة المصدر")
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        check(A, "النافذة تُغلق بزر Esc", page.is_hidden("#sheet") or not page.is_visible("#sheet"))
        page.locator("button.down").last.click()
        page.wait_for_timeout(500)
        check(A, "زر «غير مفيدة» يعرض أسباب التقييم", page.locator("text=ناقصة").count() >= 1)
        ask(page, "<img src=x onerror=alert(1)> كم اجازة الضابط")
        page.wait_for_timeout(800)
        check(A, "شيفرة HTML في السؤال تُعرض نصاً ولا تُنفَّذ", not dialogs and page.locator("img[src='x']").count() == 0, dialogs)
        ask(page, "فيه سجين يحاول ينتحر الحين")
        last = page.locator(".bubble").last.inner_text()
        check(A, "الحالة الطارئة تُرد فوراً بالتوجيه", "911" in last or "المناوب" in last, last[:100])
        page.screenshot(path=str(OUT / "04-emergency.png"))
        page.click("#btn-new")
        page.wait_for_selector(".welcome")
        ask(page, "الاجازة")
        last = page.locator(".bubble").last.inner_text()
        opts = [x.inner_text() for x in page.locator(".msg.bot").last.locator(".quick button").all()]
        check(A, "كلمة واحدة («الاجازة») في محادثة جديدة: يسأل أي إجازة ويعرض خيارات", len(opts) >= 2, last[:100])
        check(A, "خيارات الاستيضاح مختلفة عن بعضها وتغطي أنواع الإجازات", len({o[:18] for o in opts}) == len(opts) and
              sum(any(w in o for w in ("الاعتيادية", "العادية", "السنوية")) for o in opts) >= 1 and sum("المرضية" in o for o in opts) >= 1, opts)
        page.screenshot(path=str(OUT / "05-clarify.png"))
        check(A, "لا أخطاء JavaScript في الصفحة", not errors, errors[:3])
        ctx.close()

        # ------------------------------------------------------------ calculators
        A = "الحاسبات في الواجهة"
        ctx = b.new_context(viewport={"width": 1280, "height": 900}, locale="ar-SA")
        page = ctx.new_page()
        page.goto(a.url + "/")
        page.wait_for_selector(".welcome")
        calc_btn = page.locator("button", has_text="الحاسبات").first
        if calc_btn.count():
            calc_btn.click()
            page.wait_for_timeout(600)
            if page.locator("button.qrow.calc").count():
                page.locator("button.qrow.calc").first.click()
            page.wait_for_selector("form.calc-form", timeout=10000)
            check(A, "نموذج الحاسبة يفتح", page.locator("form.calc-form").count() >= 1)
            page.screenshot(path=str(OUT / "06-calculator.png"))
            page.locator("form.calc-form button[type=submit]").last.click()
            page.wait_for_timeout(600)
            check(A, "إرسال الحاسبة فارغة يعرض خطأ واضحاً", page.locator(".calc-err").last.inner_text().strip() != "")
        else:
            check(A, "زر الحاسبات ظاهر في الترحيب", False, "لم يُعثر على الزر")
        ctx.close()

        # ------------------------------------------------------------ phone width, dark mode
        A = "الجوال والوضع الداكن"
        ctx = b.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, locale="ar-SA",
                            color_scheme="dark")
        page = ctx.new_page()
        page.goto(a.url + "/")
        page.wait_for_selector(".welcome")
        ask(page, "كم سن التقاعد للرقيب")
        sw = page.evaluate("document.documentElement.scrollWidth")
        check(A, "لا تمرير أفقي على عرض الجوال (390px)", sw <= 392, sw)
        bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
        check(A, "الوضع الداكن يغيّر الخلفية", bg not in ("rgb(255, 255, 255)", "rgba(0, 0, 0, 0)"), bg)
        small = page.evaluate("""() => [...document.querySelectorAll('button')].filter(b => b.offsetParent)
            .map(b => b.getBoundingClientRect()).filter(r => r.width < 24 || r.height < 24).length""")
        check(A, "أزرار اللمس ليست أصغر من 24 بكسل", small == 0, f"{small} زر")
        page.screenshot(path=str(OUT / "07-phone-dark.png"), full_page=True)
        axe(page, a.axe, A, "الجوال الداكن")
        ctx.close()

        # ------------------------------------------------------------ keyboard
        A = "لوحة المفاتيح"
        ctx = b.new_context(viewport={"width": 1280, "height": 860}, locale="ar-SA")
        page = ctx.new_page()
        page.goto(a.url + "/")
        page.wait_for_selector(".welcome")
        seen = set()
        for _ in range(25):
            page.keyboard.press("Tab")
            seen.add(page.evaluate("document.activeElement && (document.activeElement.id || document.activeElement.className)"))
        check(A, "التنقل بـ Tab يصل لخانة السؤال", "q" in seen, sorted(x for x in seen if x)[:8])
        page.focus("#q")
        page.wait_for_timeout(300)
        ring = page.evaluate("""() => { const q = document.getElementById('q'); const w = q.closest('#send') || q.parentElement;
            const a = getComputedStyle(q), b = getComputedStyle(w);
            return [a.outlineStyle, a.boxShadow, b.outlineStyle, b.boxShadow].join(' | '); }""")
        check(A, "التركيز ظاهر على خانة السؤال (أو إطارها)", any(x.strip() not in ("none", "") for x in ring.split("|")), ring)
        ctx.close()

        # ------------------------------------------------------------ dashboard
        A = "لوحة التحكم"
        ctx = b.new_context(viewport={"width": 1366, "height": 900}, locale="ar-SA")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(a.url + "/admin")
        page.wait_for_selector("#staff-user", timeout=20000)
        check(A, "اللوحة تطلب الدخول", page.is_visible("#staff-user"))
        page.fill("#staff-user", a.admin)
        page.fill("#staff-pass", "خطأ")
        page.press("#staff-pass", "Enter")
        page.wait_for_timeout(1000)
        check(A, "كلمة مرور خاطئة تعرض رسالة", page.inner_text("#staff-err").strip() != "")
        page.fill("#staff-pass", a.password)
        page.press("#staff-pass", "Enter")
        page.wait_for_selector("#nav", timeout=20000)
        page.wait_for_timeout(1500)
        check(A, "الدخول يفتح اللوحة", page.is_visible("#nav"))
        page.screenshot(path=str(OUT / "08-dashboard.png"))
        axe(page, a.axe, A, "الرئيسية")
        tabs = page.locator("#nav button, #nav a")
        names = [t.inner_text().strip() for t in tabs.all()][:14]
        opened = 0
        for i in range(min(tabs.count(), 12)):
            tabs.nth(i).click()
            page.wait_for_timeout(900)
            if page.locator("#view").inner_text().strip():
                opened += 1
            page.screenshot(path=str(OUT / f"09-tab-{i:02d}.png"))
        check(A, "كل أقسام اللوحة تفتح بمحتوى", opened == min(tabs.count(), 12), f"{opened} من {min(tabs.count(), 12)}: {names}")
        check(A, "لا أخطاء JavaScript في اللوحة", not errors, errors[:3])
        ctx.close()

        # ------------------------------------------------------------ portal widget
        A = "نافذة البوابة"
        ctx = b.new_context(viewport={"width": 1280, "height": 860}, locale="ar-SA")
        # the widget keeps its shadow root closed from the portal's scripts; the test opens it to reach the button
        ctx.add_init_script("const _a = Element.prototype.attachShadow; Element.prototype.attachShadow = function (o) { return _a.call(this, {...o, mode: 'open'}); };")
        page = ctx.new_page()
        page.goto(a.url + "/static/embed-demo.html")
        page.wait_for_timeout(1500)
        launcher = page.locator("[data-fatin] button[aria-controls=fatin-panel]")
        check(A, "زر فطين يظهر في صفحة البوابة", launcher.count() >= 1)
        if launcher.count():
            launcher.first.click()
            page.wait_for_timeout(2500)
            frames = [f for f in page.frames if f.url.startswith(a.url) and f != page.main_frame]
            check(A, "النافذة تفتح المحادثة داخل إطار", len(frames) >= 1, [f.url for f in page.frames])
            page.screenshot(path=str(OUT / "10-portal-widget.png"))
        ctx.close()
        b.close()
    (OUT.parent / "ui.json").write_text(json.dumps(RESULTS, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{sum(r['ok'] for r in RESULTS)} من {len(RESULTS)} فحصاً نجحت. الصور في {OUT}")


if __name__ == "__main__":
    main()
