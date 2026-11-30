"use strict";
// Fatin dashboard: operations (usage, quality, health) and development (review loop, knowledge base,
// suggestions, test console, evaluation, tuning, users, audit, training data). No external libraries.
(() => {
  const $ = id => document.getElementById(id);
  const SVGNS = "http://www.w3.org/2000/svg";

  // h("div.card", {onclick}, child, "text", ...) — builds DOM without innerHTML, so data is never parsed as HTML
  function h(spec, attrs, ...kids) {
    const [tag, ...cls] = spec.split(".");
    const e = document.createElement(tag || "div");
    if (cls.length) e.className = cls.join(" ");
    if (attrs && (typeof attrs !== "object" || attrs instanceof Node || Array.isArray(attrs))) { kids.unshift(attrs); attrs = null; }
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else if (k === "value") e.value = v;
      else if (k === "checked") e.checked = !!v;
      else e.setAttribute(k, v === true ? "" : v);
    }
    add(e, kids);
    return e;
  }
  function add(e, kids) {
    for (const k of kids.flat(Infinity)) if (k != null && k !== false) e.append(k instanceof Node ? k : String(k));
    return e;
  }
  function svg(tag, attrs) { const e = document.createElementNS(SVGNS, tag); for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v); return e; }

  const nf = new Intl.NumberFormat("ar-SA");
  const fmt = n => (n == null ? "—" : nf.format(n));
  const pct = (n, d = 0) => (n == null ? "—" : nf.format(Number((n * 100).toFixed(d))) + "٪");
  const when = t => (t ? new Date(t * 1000).toLocaleString("ar-SA", { dateStyle: "medium", timeStyle: "short" }) : "—");
  const KIND = { answer: "إجابة", clarify_system: "استيضاح النظام", clarify_question: "استيضاح السؤال", not_found: "لا توجد إجابة" };
  const INTENT = { greeting: "تحية", thanks: "شكر", bye: "وداع", identity: "سؤال عن فطين", private: "طلب بيانات أشخاص", emergency: "حالة طارئة",
    distress: "ضيق شخصي", abuse: "إساءة", feedback: "اعتراض على إجابة" };
  KIND.forms = "طلب نموذج";
  const kindName = k => (k && k.startsWith("chat:") ? INTENT[k.slice(5)] || k.slice(5) : KIND[k] || k || "—");
  const FLAG = { unstated: "اجتهادية", conflict: "تعارض", commentary: "تعليق", short_answer: "إجابة مقتضبة", vague_question: "سؤال عام", text_artifact: "تشوّه نصي", article_text: "نص المادة", sourced: "من مصدر معتمد", unsourced: "بلا مصدر", superseded: "يخالف مصدراً معتمداً" };
  const SOURCE = { import: "الاستيراد", admin: "اللوحة", correction: "تصحيح مراجعة", official: "نص رسمي" };
  const ROLE = { user: "موظف", editor: "محرر", admin: "مشرف" };
  const STATUS = { active: "فعّال", disabled: "موقوف", deleted: "محذوف" };

  const S = { me: null, systems: [], section: null };

  async function api(path, body, method) {
    const opt = { credentials: "same-origin", headers: {} };
    if (body !== undefined || method) {
      opt.method = method || "POST";
      opt.headers = { "Content-Type": "application/json", "X-Fatin": "1" };
      if (body !== undefined) opt.body = JSON.stringify(body);
    }
    const r = await fetch(path, opt);
    if (!r.ok) {
      let d = "";
      try { const j = await r.json(); d = typeof j.detail === "string" ? j.detail : (j.detail && j.detail[0] && j.detail[0].msg) || ""; } catch (e) { /* not json */ }
      const err = new Error(d || `تعذر تنفيذ الطلب (${r.status})`); err.status = r.status; throw err;
    }
    const ct = r.headers.get("content-type") || "";
    return ct.includes("json") ? r.json() : r.text();
  }
  const get = p => api(p);
  const post = (p, b) => api(p, b === undefined ? {} : b);

  let toastTimer;
  function toast(msg, bad) {
    const t = $("toast"); t.textContent = msg; t.className = "toast" + (bad ? " err" : ""); t.hidden = false;
    clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, bad ? 5000 : 2600);
  }
  // wraps a button action: disables while running, reports errors
  function act(btn, fn) {
    return async ev => {
      if (ev) ev.preventDefault();
      if (btn) btn.disabled = true;
      try { await fn(); } catch (e) { toast(e.message, true); if (e.status === 401) setTimeout(() => location.assign("/"), 1200); }
      finally { if (btn) btn.disabled = false; }
    };
  }
  const isAdmin = () => S.me && S.me.role === "admin";
  const head = (title, desc, ...tools) => h("div.sec-head", h("div", h("h2", title), desc ? h("p", desc) : null), h("div.tools", tools));
  const empty = text => h("div.empty", text);
  const table = (cols, rows) => h("div.tablewrap", h("table", h("thead", h("tr", cols.map(c => h("th", c.num ? { class: "num" } : null, c.t)))), h("tbody", rows)));
  const flagPills = flags => (flags || []).map(f => h(f === "article_text" ? "span.pill.ok" : "span.pill.warn", FLAG[f] || f));
  const systemSelect = (value, withAll, attrs) => h("select", attrs || {}, withAll ? h("option", { value: "" }, "كل الأنظمة") : null,
    S.systems.map(s => h("option", { value: s.name, selected: s.name === value }, s.name)));

  // ---------------------------------------------------------------- routing
  const SECTIONS = { overview, conversations, asked, coverage, health, reviews: () => reviewQueue("rating"), gaps: () => reviewQueue("gap"), kb, systems, forms, console: testConsole, eval: evaluation, settings, users, audit, training };
  const ADMIN_ONLY = new Set(["users", "audit", "training"]);

  async function route() {
    let name = location.hash.slice(1) || "overview";
    if (!SECTIONS[name] || (ADMIN_ONLY.has(name) && !isAdmin())) name = "overview";
    S.section = name;
    document.querySelectorAll("#nav a").forEach(a => a.setAttribute("aria-current", a.getAttribute("href") === "#" + name ? "page" : "false"));
    const v = $("view"); v.textContent = ""; v.append(h("div.sec", h("div.empty", "جارٍ التحميل…")));
    try {
      const node = await SECTIONS[name]();
      if (S.section !== name) return;
      v.textContent = ""; v.append(node); v.scrollTop = 0;
    } catch (e) {
      v.textContent = ""; v.append(h("div.sec", h("div.empty", e.message)));
      if (e.status === 401) setTimeout(() => location.assign("/"), 1200);
    }
  }
  const rerender = () => route();

  async function boot() {
    let me;
    try { me = await get("/api/me"); } catch (e) { me = { authenticated: false }; }
    if (!me.authenticated || !["editor", "admin"].includes(me.role)) {
      if (me.authenticated && me.role === "user") $("denied-msg").textContent = "حسابك بصلاحية موظف. لوحة التحكم للمحررين والمشرفين فقط.";
      if (me.auth === "ldap") $("staff-user").placeholder = "اسم المستخدم في شبكة الجهة";
      $("denied").hidden = false; $("staff-user").focus();
      $("staff-login").addEventListener("submit", async e => {
        e.preventDefault(); $("staff-err").textContent = "";
        try {
          await post("/api/login", { username: $("staff-user").value, password: $("staff-pass").value });
          location.reload();
        } catch (err) { $("staff-err").textContent = err.message; $("staff-pass").value = ""; }
      });
      return;
    }
    S.me = me;
    $("who").textContent = `${me.display_name} · ${ROLE[me.role]}`;
    document.querySelectorAll("[data-admin]").forEach(e => { e.hidden = !isAdmin(); });
    const sys = await get("/api/systems");
    S.systems = sys.systems; S.reasons = sys.reasons;
    $("dash").hidden = false;
    window.addEventListener("hashchange", route);
    $("btn-logout").onclick = async () => { try { await post("/api/logout"); } catch (e) { /* ignore */ } location.assign("/"); };
    refreshBadges();
    setInterval(refreshBadges, 60000);
    route();
  }

  async function refreshBadges() {
    try {
      const o = await get("/api/admin/overview?days=1");
      for (const [id, n] of [["b-reviews", o.kpis.open_reviews], ["b-gaps", o.kpis.open_gaps]]) { $(id).hidden = !n; $(id).textContent = fmt(n); }
    } catch (e) { /* the badge is a convenience */ }
  }

  // ---------------------------------------------------------------- overview
  let days = 30;
  async function overview() {
    const o = await get(`/api/admin/overview?days=${days}`);
    const k = o.kpis;
    const bot = (k.answers || 0) + (k.clarify || 0) + (k.not_found || 0);
    const seg = h("div.seg", [7, 30, 90].map(d => h("button", { type: "button", "aria-pressed": String(d === days), onclick: () => { days = d; rerender(); } }, `${fmt(d)} يوماً`)));
    const tile = (v, l, cls, t) => h("div.kpi" + (cls ? "." + cls : ""), h("div.v", v), h("div.l", l), t ? h("div.t", t) : null);
    // Quality measures shown against the target management signed off on.
    const goal = (label, value, shown, target, targetText, note) => {
      const state = value == null ? "none" : value >= target ? "good" : value >= target * 0.85 ? "warn" : "bad";
      const word = { none: "لا توجد بيانات كافية", good: "يحقق الهدف", warn: "قريب من الهدف", bad: "دون الهدف" }[state];
      const meter = h("div.goal-meter", { role: "img", "aria-label": `${label}: ${shown}، الهدف ${targetText}` });
      if (value != null) { const f = h("span"); f.style.width = Math.min(100, value / Math.max(target, 1e-9) * 100) + "%"; meter.append(f); }
      return h("div.goal." + state, h("div.goal-l", label), h("div.goal-v", shown),
        meter, h("div.goal-t", h("b", word), ` · الهدف ${targetText}`), note ? h("div.goal-n", note) : null);
    };
    const answered = bot ? k.answers / bot : null;
    const goals = h("div.goals",
      goal("إجابات مفيدة", k.helpful_pct == null ? null : k.helpful_pct / 100, k.helpful_pct == null ? "—" : fmt(k.helpful_pct) + "٪", 0.8, "٨٠٪", `من ${fmt(k.rated)} تقييم`),
      goal("تقييم التجربة", k.session_avg == null ? null : k.session_avg / 5, k.session_avg == null ? "—" : fmt(k.session_avg) + " من ٥", 0.8, "٤ من ٥", `${fmt(k.session_ratings)} تقييم`),
      goal("أسئلة أُجيبت مباشرة", answered, answered == null ? "—" : pct(answered), 0.85, "٨٥٪", `${fmt(k.clarify)} استيضاح، ${fmt(k.not_found)} بلا إجابة`),
      goal("صياغات مطابقة للمصدر", k.grounded_rate, k.grounded_rate == null ? "—" : pct(k.grounded_rate), 0.99, "٩٩٪", "ما خالف المصدر يُستبدل بالنص الحرفي"));
    const pending = k.open_reviews + k.open_gaps;
    const action = h("section.action" + (pending ? "" : ".clear"), { "aria-label": "يحتاج إجراء" },
      h("h3", pending ? "يحتاج إجراء" : "لا شيء ينتظر المراجعة"),
      pending ? h("div.action-items",
        k.open_reviews ? h("a", { href: "#reviews" }, h("b", fmt(k.open_reviews)), "تقييم سلبي ينتظر المراجعة") : null,
        k.open_gaps ? h("a", { href: "#gaps" }, h("b", fmt(k.open_gaps)), "سؤال بلا إجابة قد يحتاج بنداً جديداً") : null)
        : h("p", "كل التقييمات السلبية والأسئلة غير المجابة رُوجعت."));
    const kpis = h("div.kpis.usage",
      tile(fmt(k.questions), "أسئلة الموظفين"),
      tile(fmt(k.conversations), "محادثات", null, `${fmt(k.active_users)} جهاز أو حساب مختلف`),
      tile(k.latency_p50 == null ? "—" : fmt((k.latency_p50 / 1000).toFixed(1)) + " ث", "زمن الإجابة (الوسيط)", null, k.latency_p90 == null ? null : `٩٠٪ خلال ${fmt((k.latency_p90 / 1000).toFixed(1))} ث`),
      h("a.kpi.link" + (k.urgent ? ".bad" : ""), { href: "#conversations", onclick: () => { convq.filter = "urgent"; } }, h("div.v", fmt(k.urgent)), h("div.l", "حالات طارئة أو ضيق أُبلغ عنها"), h("div.t", "عرض المحادثات")));
    const intents = o.intents.length ? h("div.bars", o.intents.map(x => h("div.bar-row", h("span", INTENT[x.intent] || x.intent),
      h("div.track", fillBar(x.n / Math.max(...o.intents.map(y => y.n)), ["emergency", "distress", "private"].includes(x.intent))), h("b", fmt(x.n)))))
      : empty("لا توجد رسائل من هذا النوع في الفترة.");

    const mix = bot ? h("div.mix", { role: "img", "aria-label": "توزيع قرارات فطين" },
      [["answer", k.answers], ["clarify", k.clarify], ["nf", k.not_found]].map(([c, n]) => n ? h("span.k-" + c, { style: null, "data-w": n / bot }) : null)) : null;
    if (mix) mix.querySelectorAll("span").forEach(s => { s.style.width = (Number(s.dataset.w) * 100) + "%"; });

    const bySystem = o.by_system.length ? table(
      [{ t: "النظام" }, { t: "إجابات", num: 1 }, { t: "مفيدة", num: 1 }, { t: "غير مفيدة", num: 1 }, { t: "نسبة الإفادة", num: 1 }],
      o.by_system.map(r => { const rated = (r.up || 0) + (r.down || 0); return h("tr", h("td", r.system || "—"), h("td.num", fmt(r.answers)), h("td.num", fmt(r.up)), h("td.num", fmt(r.down)), h("td.num", rated ? pct(r.up / rated) : "—")); }))
      : empty("لا توجد إجابات في هذه الفترة.");
    const maxR = Math.max(1, ...o.reasons.map(r => r.n));
    const reasons = o.reasons.length ? h("div.bars", o.reasons.map(r => h("div.bar-row", h("span", r.reason), h("div.track", fillBar(r.n / maxR, true)), h("b", fmt(r.n))))) : empty("لا توجد تقييمات سلبية في هذه الفترة.");

    return h("div.sec",
      head("نظرة عامة", "جودة إجابات فطين واستخدامه، مقارنةً بالأهداف المعتمدة.", seg,
        h("a.btn.ghost.sm", { href: `/api/admin/report.csv?days=${days}` }, "تصدير التقرير (CSV)")),
      action,
      goals,
      kpis,
      h("div.cols.wide",
        h("div.card", h("h3", "الأسئلة يومياً حسب القرار"), dailyChart(o.daily), legend()),
        h("div.card", h("h3", "توزيع القرارات"), mix || empty("لا توجد بيانات."), legend(),
          h("p.hint", "الاستيضاح مقصود حين يكون السؤال عاماً؛ ارتفاع «بلا إجابة» يعني فجوات في البيانات تستحق الإضافة."),
          h("a.btn.ghost.sm", { href: "#gaps" }, "عرض الأسئلة التي بلا إجابة"))),
      h("div.cols",
        h("div.card", h("h3", "نسبة الإجابات المفيدة يومياً"), trendChart(o.daily),
          h("p.hint", "من تقييمات الموظفين لكل يوم. الخط المتقطع هدف ٨٠٪.")),
        h("div.card", h("h3", "رسائل ليست أسئلة نظامية"), intents,
          h("p.hint", "تحية وشكر وسؤال عن فطين، وطلبات بيانات أشخاص وحالات طارئة يرد عليها فطين بنص معتمد."))),
      h("div.cols",
        h("div.card", h("h3", "الإجابات حسب النظام"), bySystem, h("a.btn.ghost.sm", { href: "#coverage" }, "تغطية المحتوى لكل نظام")),
        h("div.card", h("h3", "أسباب التقييم السلبي"), reasons, h("a.btn.ghost.sm", { href: "#reviews" }, "مراجعة التقييمات"))));
  }

  // helpful share per day: a line against the 80% target
  function trendChart(rows) {
    const pts = rows.filter(r => (r.up || 0) + (r.down || 0) > 0);
    if (!pts.length) return empty("لا توجد تقييمات في هذه الفترة.");
    const W = 640, H = 200, L = 40, B = 26, T = 10;
    const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img", "aria-label": "نسبة الإجابات المفيدة يومياً" });
    const y = v => T + (H - T - B) * (1 - v);
    for (const v of [0, 0.5, 1]) {
      s.append(svg("line", { x1: L, x2: W - 4, y1: y(v), y2: y(v), class: "gl" }));
      const t = svg("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end" }); t.textContent = pct(v); s.append(t);
    }
    s.append(svg("line", { x1: L, x2: W - 4, y1: y(0.8), y2: y(0.8), class: "target" }));
    const x = i => pts.length === 1 ? (L + W) / 2 : L + 8 + i * (W - L - 20) / (pts.length - 1);
    const val = r => r.up / (r.up + r.down);
    s.append(svg("polyline", { points: pts.map((r, i) => `${x(i)},${y(val(r))}`).join(" "), class: "line" }));
    pts.forEach((r, i) => {
      const c = svg("circle", { cx: x(i), cy: y(val(r)), r: 3.5, class: "pt" });
      const tt = svg("title"); tt.textContent = `${r.day}: ${pct(val(r))} من ${fmt(r.up + r.down)} تقييم`; c.append(tt); s.append(c);
      if (pts.length <= 14 || i % Math.ceil(pts.length / 10) === 0) { const t = svg("text", { x: x(i), y: H - 8, "text-anchor": "middle" }); t.textContent = r.day.slice(5); s.append(t); }
    });
    return s;
  }

  // ---------------------------------------------------------------- conversations (read-only, no names)
  const convq = { days: 7, filter: "all", q: "", offset: 0 };
  const CONV_FILTER = { all: "كل المحادثات", not_found: "فيها سؤال بلا إجابة", down: "فيها تقييم سلبي", fallback: "عُرض فيها نص المصدر بدل الصياغة",
    urgent: "حالات طارئة أو ضيق", private: "طلبات بيانات أشخاص" };
  async function conversations() {
    const p = new URLSearchParams(Object.entries(convq).filter(([, v]) => v !== "" && v != null));
    const data = await get("/api/admin/conversations?" + p.toString());
    const search = h("input", { type: "search", value: convq.q, placeholder: "ابحث في أسئلة الموظفين", "aria-label": "بحث في الأسئلة" });
    const filter = h("select", { "aria-label": "التصفية" }, Object.entries(CONV_FILTER).map(([v, t]) => h("option", { value: v, selected: v === convq.filter }, t)));
    const range = h("select", { "aria-label": "الفترة" }, [1, 7, 30, 90].map(d => h("option", { value: d, selected: d === convq.days }, d === 1 ? "اليوم" : `آخر ${fmt(d)} يوماً`)));
    const apply = () => { Object.assign(convq, { q: search.value.trim(), filter: filter.value, days: Number(range.value), offset: 0 }); rerender(); };
    search.addEventListener("keydown", e => { if (e.key === "Enter") apply(); });
    [filter, range].forEach(x => x.addEventListener("change", apply));
    const marks = r => [r.urgent ? h("span.pill.no", "طارئ") : null, r.not_found ? h("span.pill.warn", `${fmt(r.not_found)} بلا إجابة`) : null,
      r.down ? h("span.pill.no", `${fmt(r.down)} سلبي`) : null, r.up ? h("span.pill.ok", `${fmt(r.up)} مفيد`) : null, r.score ? h("span.pill.mute", `التجربة ${fmt(r.score)}/٥`) : null];
    const rows = data.rows.map(r => h("tr.click", { tabindex: 0, onclick: () => conversationDrawer(r.id), onkeydown: e => { if (e.key === "Enter") conversationDrawer(r.id); } },
      h("td", when(r.created)), h("td.clip", h("div.two", r.first_question || "—")), h("td.num", fmt(r.questions)), h("td", marks(r))));
    const pages = h("div.pager", `${fmt(data.total ? convq.offset + 1 : 0)}–${fmt(Math.min(convq.offset + 50, data.total))} من ${fmt(data.total)}`,
      h("button.btn.ghost.sm", { type: "button", disabled: convq.offset === 0, onclick: () => { convq.offset = Math.max(0, convq.offset - 50); rerender(); } }, "السابق"),
      h("button.btn.ghost.sm", { type: "button", disabled: convq.offset + 50 >= data.total, onclick: () => { convq.offset += 50; rerender(); } }, "التالي"));
    return h("div.sec",
      head("المحادثات", "ما سأله الموظفون وكيف أجاب فطين، دون أسماء. فتح أي محادثة يُسجَّل في سجل العمليات."),
      h("div.card", h("div.formgrid", h("label.field.full", search), filter, range)),
      data.rows.length ? h("div.card", table([{ t: "الوقت" }, { t: "أول سؤال" }, { t: "الأسئلة", num: 1 }, { t: "علامات" }], rows), pages) : empty("لا توجد محادثات مطابقة."));
  }

  async function conversationDrawer(id) {
    const c = await get(`/api/admin/conversations/${id}`);
    const items = c.messages.map(m => m.role === "user"
      ? h("div.turn.user", h("div.who", "الموظف · " + when(m.created)), h("p", m.text))
      : h("div.turn.bot" + (m.kind && m.kind.includes("emergency") ? ".urgent" : ""),
        h("div.who", "فطين · ", h("b", kindName(m.kind)), m.system ? ` · ${m.system}` : "", m.latency_ms != null ? ` · ${fmt((m.latency_ms / 1000).toFixed(1))} ث` : ""),
        h("p", m.text || "—"),
        h("div.meta", m.grounded === 0 ? h("span.pill.warn", "عُرض نص المصدر") : m.grounded === 1 ? h("span.pill.ok", "صياغة مطابقة") : null,
          m.rating ? h("span.pill." + (m.rating === "up" ? "ok" : "no"), m.rating === "up" ? "مفيدة" : `غير مفيدة${m.reason ? ": " + m.reason : ""}`) : null,
          m.cover != null && m.kind === "answer" ? h("span", `تطابق الكلمات ${pct(m.cover)}`) : null),
        m.sources && m.sources.length ? h("details", h("summary", `البنود المستخدمة (${fmt(m.sources.length)})`),
          h("ul.srcs", m.sources.map(x => h("li", h("button.linkish", { type: "button", onclick: () => entryDrawer(x.id) }, x.question), h("span.sub", ` · ${x.system}${x.article ? " · المادة " + fmt(x.article) : ""}`))))) : null));
    drawer(`محادثة ${fmt(c.id)}`, [h("div.meta", h("span", when(c.created)), h("span", c.visitor ? "من البوابة" : "بحساب"), c.score ? h("span", `تقييم التجربة ${fmt(c.score)} من ٥`) : null),
      h("div.transcript", items)]);
  }

  // ---------------------------------------------------------------- what employees ask about (for management)
  const CATEGORY = { officer: "ضباط", individual: "أفراد", civilian: "مدنيون", unknown: "غير محددة" };
  const CALC = { promotion: "موعد الترقية", retirement_age: "سن التقاعد", pension: "المعاش أو المكافأة", leave: "رصيد الإجازة" };
  async function asked() {
    const d = await get(`/api/admin/insights?days=${days}`);
    const seg = h("div.seg", [7, 30, 90].map(n => h("button", { type: "button", "aria-pressed": String(n === days), onclick: () => { days = n; rerender(); } }, `${fmt(n)} يوماً`)));
    const maxT = Math.max(1, ...d.top.map(r => r.asked));
    const catMix = c => Object.entries(c || {}).filter(([k]) => k !== "unknown").sort((a, b) => b[1] - a[1]).map(([k, n]) => `${CATEGORY[k] || k} ${fmt(n)}`).join("، ");
    const top = d.top.length ? table([{ t: "الموضوع (البند الذي أجاب)" }, { t: "النظام" }, { t: "مرات السؤال" }, { t: "نسبة الإفادة", num: 1 }, { t: "من سأل" }],
      d.top.map(r => h("tr",
        h("td.clip", h("button.linkish", { type: "button", onclick: () => entryDrawer(r.entry_id) }, r.question || r.entry_id), r.article ? h("div.sub", `المادة ${fmt(r.article)}`) : null),
        h("td", r.system || "—"),
        h("td", h("div.bar-row.compact", h("div.track", fillBar(r.asked / maxT)), h("b", fmt(r.asked)))),
        h("td.num" + (r.helpful_pct != null && r.helpful_pct < 60 ? ".bad" : ""), r.helpful_pct == null ? "—" : fmt(r.helpful_pct) + "٪"),
        h("td", catMix(r.categories) || "—"))))
      : empty("لا توجد إجابات في هذه الفترة.");
    const cats = Object.entries(d.by_category || {}).filter(([k]) => k !== "unknown");
    const maxC = Math.max(1, ...cats.map(([, n]) => n));
    const unknown = (d.by_category || {}).unknown || 0;
        const byCat = cats.length ? h("div.bars", cats.sort((a, b) => b[1] - a[1]).map(([k, n]) => h("div.bar-row", h("span", CATEGORY[k] || k), h("div.track", fillBar(n / maxC)), h("b", fmt(n)))),
      unknown ? h("p.hint", `${fmt(unknown)} إجابة لم تصل صفة صاحبها.`) : null) : empty("لم تصل صفة أي سائل بعد.");
    const maxD = Math.max(1, ...d.by_department.map(r => r.asked));
    const byDept = d.by_department.length ? h("div.bars", d.by_department.map(r => h("div.bar-row", h("span", r.department), h("div.track", fillBar(r.asked / maxD)), h("b", fmt(r.asked)))))
      : empty("لم تصل إدارة أي سائل بعد.");
    const calcs = d.calculators.length ? table([{ t: "الحاسبة" }, { t: "مرات الاستخدام", num: 1 }, { t: "أشخاص أو أجهزة", num: 1 }],
      d.calculators.map(r => h("tr", h("td", CALC[r.calc] || r.calc), h("td.num", fmt(r.uses)), h("td.num", fmt(r.people)))))
      : empty("لم تُستخدم الحاسبات في هذه الفترة.");
    const weak = d.top.filter(r => r.helpful_pct != null && r.helpful_pct < 60 && (r.up + r.down) >= 3);
    return h("div.sec",
      head("ما يسأل عنه الموظفون", `أكثر المواضيع سؤالاً في آخر ${fmt(d.days)} يوماً، محسوبة بالبند الذي أجاب كل سؤال. لا أسماء ولا نصوص أسئلة.`, seg),
      weak.length ? h("section.action", h("h3", "مواضيع كثيرة السؤال ضعيفة الإفادة"),
        h("p", `${fmt(weak.length)} من أكثر المواضيع سؤالاً قيّم الموظفون إجاباتها مفيدة بأقل من ٦٠٪. راجع بنودها أو أضف نص المادة الرسمي.`),
        h("a.btn.ghost.sm", { href: "#reviews" }, "مراجعة التقييمات")) : null,
      h("div.card", h("h3", `أكثر المواضيع سؤالاً (${fmt(d.answers)} إجابة)`), top,
        h("p.hint", "الأسئلة المختلفة التي أجابها البند نفسه تُعدّ موضوعاً واحداً. افتح الموضوع لترى بنده.")),
      h("div.cols",
        h("div.card", h("h3", "حسب الصفة"), byCat),
        h("div.card", h("h3", "حسب الإدارة"), byDept)),
      d.identified_users ? null : h("div.note.info", "تظهر صفة السائل (ضابط، فرد، مدني) وإدارته بعد ربط فطين ببوابة الجهة، فهي التي ترسلهما مع كل دخول. فطين لا يسأل الموظف عنهما."),
      h("div.card", h("h3", "استخدام الحاسبات"), calcs,
        h("p.hint", "يُسجَّل نوع الحاسبة ووقت استخدامها فقط، لا ما أدخله الموظف.")));
  }

  // ---------------------------------------------------------------- content coverage
  async function coverage() {
    const d = await get(`/api/admin/coverage?days=${days}`);
    const max = Math.max(1, ...d.rows.map(r => r.entries));
    const rows = d.rows.map(r => {
      const thin = r.entries < 60, weak = r.helpful_pct != null && r.helpful_pct < 60;
      return h("tr",
        h("td", h("b", r.system), thin ? h("div.sub", "محتوى قليل: يحتاج بنوداً جديدة") : null),
        h("td", h("div.bar-row.compact", h("div.track", fillBar(r.entries / max)), h("b", fmt(r.entries)))),
        h("td.num", r.article_texts ? fmt(r.article_texts) : "—"),
        h("td.num", fmt(r.short_answers)), h("td.num", r.to_review ? h("a", { href: "#kb", onclick: () => { Object.assign(kbq, { system: r.system, flag: "unstated", offset: 0 }); } }, fmt(r.to_review)) : "—"),
        h("td.num", fmt(r.answers)), h("td.num" + (weak ? ".bad" : ""), r.helpful_pct == null ? "—" : fmt(r.helpful_pct) + "٪"), h("td.num", fmt(r.fallbacks)));
    });
    const thinCount = d.rows.filter(r => r.entries < 60).length;
    return h("div.sec",
      head("تغطية المحتوى", `ما تحويه قاعدة المعرفة لكل نظام، بجانب ما سأله الموظفون عنه في آخر ${fmt(d.days)} يوماً.`),
      thinCount ? h("section.action", h("h3", "أنظمة محتواها قليل"), h("p", `${fmt(thinCount)} أنظمة فيها أقل من ٦٠ بنداً. الإجابة فيها أضعف لأن فطين لا يجيب إلا مما لديه؛ أضف بنوداً من نصوصها الرسمية، أو حوّل أسئلة الموظفين بلا إجابة إلى بنود.`),
        h("a.btn.ghost.sm", { href: "#gaps" }, "الأسئلة التي بلا إجابة")) : null,
      h("div.card", table([{ t: "النظام" }, { t: "البنود" }, { t: "نصوص مواد", num: 1 }, { t: "إجابات مقتضبة", num: 1 }, { t: "تحتاج مراجعة", num: 1 },
        { t: "أُجيب منه", num: 1 }, { t: "نسبة الإفادة", num: 1 }, { t: "نص بدل الصياغة", num: 1 }], rows),
        h("p.hint", "«نصوص مواد»: بنود تحمل نص المادة نفسه، ويراه الموظف تحت كل إجابة من المادة. «نص بدل الصياغة»: إجابات لم تجتز صياغتها فحص المطابقة.")));
  }
  function fillBar(share, bad) { const f = h("div.fill" + (bad ? ".bad" : "")); f.style.width = Math.max(2, share * 100) + "%"; return f; }
  function legend() { return h("div.legend", h("span", h("i.k-answer"), "إجابة"), h("span", h("i.k-clarify"), "استيضاح"), h("span", h("i.k-nf"), "بلا إجابة")); }

  function dailyChart(rows) {
    if (!rows.length) return empty("لا توجد أسئلة في هذه الفترة.");
    const W = 640, H = 220, L = 34, B = 26, T = 10;
    const max = Math.max(1, ...rows.map(r => r.answer + r.clarify + r.not_found));
    const step = niceStep(max), top = Math.ceil(max / step) * step;
    const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img", "aria-label": "عدد الأسئلة يومياً" });
    const y = v => T + (H - T - B) * (1 - v / top);
    for (let v = 0; v <= top; v += step) {
      s.append(svg("line", { x1: L, x2: W - 4, y1: y(v), y2: y(v), class: "gl" }));
      const t = svg("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end" }); t.textContent = nf.format(v); s.append(t);
    }
    const bw = Math.min(30, (W - L - 8) / rows.length), gap = Math.min(6, bw * 0.25);
    const color = { answer: "var(--c-answer)", clarify: "var(--c-clarify)", not_found: "var(--c-nf)" };
    rows.forEach((r, i) => {
      const x = L + 4 + i * bw + gap / 2;
      let acc = 0;
      for (const k of ["answer", "clarify", "not_found"]) {
        if (!r[k]) continue;
        const rect = svg("rect", { x, width: Math.max(1, bw - gap), y: y(acc + r[k]), height: y(acc) - y(acc + r[k]), fill: color[k], rx: 2 });
        const tt = svg("title"); tt.textContent = `${r.day}: ${KIND[k] || "استيضاح"} ${r[k]}`; rect.append(tt);
        s.append(rect); acc += r[k];
      }
      if (rows.length <= 14 || i % Math.ceil(rows.length / 10) === 0) {
        const t = svg("text", { x: x + (bw - gap) / 2, y: H - 8, "text-anchor": "middle" }); t.textContent = r.day.slice(5); s.append(t);
      }
    });
    return s;
  }
  function niceStep(max) { const raw = max / 4, p = Math.pow(10, Math.floor(Math.log10(raw))); return [1, 2, 5, 10].map(m => m * p).find(v => v >= raw) || p; }

  // ---------------------------------------------------------------- health
  async function health() {
    const x = await get("/api/admin/health");
    const m = x.model || {};
    const st = (ok, title, detail, warn) => h("div.status", h("span.dot." + (ok ? "ok" : warn ? "warn" : "no")), h("div", h("b", title), h("small", detail)));
    return h("div.sec",
      head("حالة الخدمة", "مكونات فطين كما يراها هذا الخادم الآن.", h("button.btn.ghost.sm", { type: "button", onclick: rerender }, "تحديث")),
      h("div.statuses",
        st(x.database, "قاعدة البيانات", `${x.database_kind} · ${x.schema}`),
        st(m.server, "خادم النماذج", `${x.provider} · ${x.model_url}`),
        st(m.server && m.chat_model, "نموذج الصياغة", x.chat_model + (m.server && !m.chat_model ? " غير مثبت على الخادم" : ""), true),
        st(x.semantic_index, "البحث الدلالي", x.semantic_index ? `مفعّل · ${x.embed_model}` : `غير مفعّل — البحث بالكلمات فقط (${x.embed_model})`, true),
        st(x.entries > 0, "قاعدة المعرفة", `${fmt(x.entries)} بنداً فعالاً · الإصدار ${fmt(x.kb_version)}`),
        st(true, "الدخول", { local: "حسابات محلية", ldap: "الدليل المؤسسي (LDAP)", header: "الدخول الموحد عبر الوسيط" }[x.auth] || x.auth),
        st(true, "التوليد المتزامن", `حتى ${fmt(x.max_concurrent)} صياغات في آن واحد لكل عملية`)),
      m.available && m.available.length ? h("div.card", h("h3", "النماذج المثبتة على خادم النماذج"), h("div.chips", m.available.map(n => h("span.pill.mute.mono", n)))) : null,
      h("p.hint", "المقاييس التفصيلية لكل عملية متاحة لأنظمة المراقبة على /metrics (بصيغة Prometheus)."));
  }

  // ---------------------------------------------------------------- review loop
  const qState = { rating: "open", gap: "open" };
  async function reviewQueue(kind) {
    const status = qState[kind];
    const rows = await get(`/api/admin/reviews?kind=${kind}&status=${status}`);
    const seg = h("div.seg", ["open", "resolved", "dismissed"].map(s => h("button", { type: "button", "aria-pressed": String(s === status), onclick: () => { qState[kind] = s; rerender(); } },
      { open: "مفتوحة", resolved: "عولجت", dismissed: "مستبعدة" }[s])));
    const title = kind === "rating" ? "مراجعة التقييمات" : "أسئلة بلا إجابة";
    const desc = kind === "rating"
      ? "إجابات قيّمها الموظفون بأنها غير مفيدة. صحّح البند المصدر فتصل الإجابة المصححة لكل الموظفين فوراً، وتدخل في بيانات التدريب."
      : "أسئلة لم يجد لها فطين إجابة موثوقة. أضف بنداً جديداً لسد الفجوة، أو اربطها ببند موجود، أو استبعدها إن كانت خارج النطاق.";
    return h("div.sec", head(title, desc, seg),
      rows.length ? h("div.items", rows.map(r => reviewItem(kind, r, status === "open"))) : empty(status === "open" ? "لا توجد بنود مفتوحة. عمل ممتاز." : "لا توجد بنود."));
  }

  function reviewItem(kind, r, open) {
    const box = h("div.item");
    const meta = h("div.meta", h("span", when(r.created)), r.system ? h("span", r.system) : null,
      kind === "rating" && r.reason ? h("span.pill.down", r.reason) : null,
      r.status !== "open" ? h("span.pill.mute", (r.resolution || "") + (r.entry_id ? ` · ${r.entry_id}` : "")) : null);
    box.append(h("div.q", r.question || "—"), meta);
    if (kind === "rating" && r.answer) box.append(h("div", h("p.sub", "إجابة فطين:"), h("div.quote", r.answer)));
    if (!open) return box;

    const name = "src-" + r.id;
    const answerBox = h("textarea", { rows: 4, placeholder: "الإجابة الصحيحة كما يجب أن يقرأها الموظف" });
    const qBox = h("input", { type: "text", value: r.question || "", placeholder: "صيغة السؤال" });
    const sysSel = systemSelect(r.system || (S.systems[0] && S.systems[0].name));
    const note = h("input", { type: "text", placeholder: "ملاحظة للسجل (اختياري)" });
    const toEval = h("input", { type: "checkbox", checked: true });
    let picked = null;
    const pick = s => { picked = s; answerBox.value = s ? s.answer : ""; mode = s ? "edit_entry" : "new_entry"; newFields.hidden = !!s; };
    let mode = "new_entry";
    const srcs = h("div.srcs", (r.sources || []).map((s, i) => {
      const radio = h("input", { type: "radio", name, onchange: () => pick(s) });
      return h("div.src", h("label", radio, h("span", h("b", s.question), " ", h("span.sub", `${s.system}${s.article ? " · المادة " + s.article : ""} · `, h("span.mono", s.id)))), h("div.a", s.answer));
    }));
    const newRadio = h("input", { type: "radio", name, checked: true, onchange: () => pick(null) });
    const newFields = h("div.formgrid", h("label.field", "النظام", sysSel), h("label.field.full", "السؤال", qBox));
    const save = h("button.btn.sm", { type: "button" }, "حفظ التصحيح");
    const dismiss = h("button.btn.ghost.sm", { type: "button" }, "استبعاد");
    save.onclick = act(save, async () => {
      if (!answerBox.value.trim()) throw new Error("اكتب الإجابة الصحيحة");
      const body = { action: mode, answer: answerBox.value.trim(), note: note.value.trim(), add_to_eval: toEval.checked };
      if (mode === "edit_entry") body.entry_id = picked.id; else { body.system = sysSel.value; body.question = qBox.value.trim(); }
      const res = await post(`/api/admin/reviews/${r.id}/resolve`, body);
      toast(mode === "edit_entry" ? "حُدّث البند ووصل التصحيح للموظفين." : `أضيف بند جديد ${res.entry_id}.`);
      box.remove(); refreshBadges();
    });
    dismiss.onclick = act(dismiss, async () => {
      await post(`/api/admin/reviews/${r.id}/resolve`, { action: "dismiss", note: note.value.trim() });
      toast("استُبعد البند."); box.remove(); refreshBadges();
    });
    const form = h("details", h("summary", kind === "rating" ? "تصحيح الإجابة" : "سد الفجوة"),
      h("div.srcs", { style: null },
        (r.sources || []).length ? h("p.sub", kind === "rating" ? "اختر البند الذي بُنيت عليه الإجابة لتصحيحه:" : "بنود قريبة يمكن تعديلها:") : null,
        srcs,
        h("div.src", h("label", newRadio, h("b", "إضافة بند جديد بهذا السؤال"))),
        newFields,
        h("label.field", "الإجابة", answerBox),
        h("label.field", note),
        h("label.field.row", toEval, "أضف السؤال لمجموعة التقييم الآلي حتى لا يتكرر الخطأ"),
        h("div.actions", save, dismiss)));
    if (kind === "rating" && r.sources && r.sources.length) { srcs.querySelector("input").checked = true; pick(r.sources[0]); }
    box.append(form);
    return box;
  }

  // ---------------------------------------------------------------- knowledge base
  const kbq = { q: "", system: "", status: "active", flag: "", source: "", offset: 0 };
  async function kb() {
    const p = new URLSearchParams(Object.entries(kbq).filter(([, v]) => v !== "" && v != null));
    const data = await get("/api/admin/kb?" + p.toString());
    const search = h("input", { type: "search", value: kbq.q, placeholder: "ابحث في الأسئلة والإجابات أو برقم البند", "aria-label": "بحث" });
    const sys = systemSelect(kbq.system, true, { "aria-label": "النظام" });
    const status = h("select", { "aria-label": "الحالة" }, Object.entries({ active: "الفعّالة", disabled: "الموقوفة", deleted: "المحذوفة", any: "الكل" }).map(([v, t]) => h("option", { value: v, selected: v === kbq.status }, t)));
    const flag = h("select", { "aria-label": "تحتاج مراجعة" }, h("option", { value: "" }, "كل البنود"), Object.entries(FLAG).map(([v, t]) => h("option", { value: v, selected: v === kbq.flag }, "عليها: " + t)));
    const source = h("select", { "aria-label": "المصدر" }, h("option", { value: "" }, "كل المصادر"), Object.entries(SOURCE).map(([v, t]) => h("option", { value: v, selected: v === kbq.source }, t)));
    const apply = () => { Object.assign(kbq, { q: search.value.trim(), system: sys.value, status: status.value, flag: flag.value, source: source.value, offset: 0 }); rerender(); };
    search.addEventListener("keydown", e => { if (e.key === "Enter") apply(); });
    [sys, status, flag, source].forEach(s => s.addEventListener("change", apply));
    const csv = h("a.btn.ghost.sm", { href: "/api/admin/kb-review.csv" }, "تصدير بنود المراجعة (CSV)");
    const overlap = h("a.btn.ghost.sm", { href: "/api/admin/kb-official-overlap.csv", title: "البنود القديمة على مواد لها الآن نص رسمي، بجانب ذلك النص" }, "البنود القديمة مقابل النص الرسمي (CSV)");
    const addBtn = h("button.btn.sm", { type: "button", onclick: () => entryDrawer(null) }, "إضافة بند");
    const rebuild = isAdmin() ? h("button.btn.ghost.sm", { type: "button" }, "إعادة بناء من الملف الأصلي") : null;
    if (rebuild) rebuild.onclick = act(rebuild, async () => {
      if (!(await confirmBox("إعادة تنظيف الملف الأصلي واستيراده؟ تعديلات اللوحة محفوظة ولن تُستبدل."))) return;
      const r = await post("/api/admin/kb/rebuild");
      toast(`اكتمل: ${fmt(r.import.added)} جديد، ${fmt(r.import.updated)} محدّث، ${fmt(r.import.kept_admin)} تعديل لوحة محفوظ.`); rerender();
    });
    const rows = data.rows.map(r => h("tr.click", { onclick: () => entryDrawer(r.id), tabindex: 0, onkeydown: e => { if (e.key === "Enter") entryDrawer(r.id); } },
      h("td", h("span.mono", r.id)),
      h("td.clip", h("div.two", r.question)),
      h("td.clip", h("div.two.sub", r.answer)),
      h("td", r.system),
      h("td", r.status !== "active" ? h("span.pill.mute", STATUS[r.status]) : null, flagPills(r.flags), r.source !== "import" ? h("span.pill.ok", SOURCE[r.source]) : null)));
    const pages = h("div.pager", `${fmt(data.total ? kbq.offset + 1 : 0)}–${fmt(Math.min(kbq.offset + 50, data.total))} من ${fmt(data.total)}`,
      h("button.btn.ghost.sm", { type: "button", disabled: kbq.offset === 0, onclick: () => { kbq.offset = Math.max(0, kbq.offset - 50); rerender(); } }, "السابق"),
      h("button.btn.ghost.sm", { type: "button", disabled: kbq.offset + 50 >= data.total, onclick: () => { kbq.offset += 50; rerender(); } }, "التالي"));
    return h("div.sec",
      head("قاعدة المعرفة", "كل بند سؤال وإجابة يجيب منه فطين. التعديل يُحفظ بإصداراته ويصل للموظفين خلال ثوانٍ.", addBtn, csv, overlap, rebuild),
      h("div.card", h("div.formgrid", h("label.field.full", search), sys, status, flag, source)),
      data.rows.length ? h("div.card", table([{ t: "البند" }, { t: "السؤال" }, { t: "الإجابة" }, { t: "النظام" }, { t: "الحالة" }], rows), pages) : empty("لا توجد بنود مطابقة."));
  }

  function drawer(title, body) {
    const bg = h("div.drawer-bg"), opener = document.activeElement;
    const close = () => { bg.remove(); d.remove(); document.removeEventListener("keydown", esc); if (opener && opener.focus) opener.focus(); };
    const esc = e => {
      if (e.key === "Escape") { close(); return; }
      if (e.key !== "Tab") return;              // keep keyboard focus inside the open panel
      const f = [...d.querySelectorAll("button, [href], input, select, textarea, summary, [tabindex]:not([tabindex='-1'])")].filter(x => !x.disabled && x.offsetParent !== null);
      if (!f.length) return;
      const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      else if (!d.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
    };
    const d = h("aside.drawer", { role: "dialog", "aria-modal": "true", "aria-label": title },
      h("header", h("h3", title), h("button.btn.ghost.sm", { type: "button", onclick: close }, "إغلاق")), h("div.body", body));
    bg.onclick = close; document.addEventListener("keydown", esc);
    document.body.append(bg, d);
    const f = d.querySelector("textarea, input, select"); if (f) f.focus();
    return close;
  }

  function confirmBox(text) {
    return new Promise(res => {
      let done = false;
      const finish = v => { if (!done) { done = true; close(); res(v); } };
      const yes = h("button.btn.sm", { type: "button", onclick: () => finish(true) }, "تأكيد");
      const no = h("button.btn.ghost.sm", { type: "button", onclick: () => finish(false) }, "إلغاء");
      const close = drawer("تأكيد", [h("p", text), h("div.actions", yes, no)]);
      yes.focus();
    });
  }

  async function entryDrawer(id) {
    const e = id ? await get(`/api/admin/kb/${encodeURIComponent(id)}`) : { system: kbq.system || (S.systems[0] && S.systems[0].name), question: "", answer: "", article: null, status: "active", flags: [], history: [] };
    const q = h("textarea", { rows: 2, value: e.question });
    const a = h("textarea", { rows: 7, value: e.answer });
    const variants0 = (e.variants || []).join("\n");
    const vars = h("textarea", { rows: 3, value: variants0, placeholder: "صيغة في كل سطر، مثل: وش عقوبة الغياب؟" });
    const sys = systemSelect(e.system);
    const art = h("input", { type: "number", min: 1, value: e.article == null ? "" : e.article, placeholder: "—" });
    const st = h("select", Object.entries(STATUS).map(([v, t]) => h("option", { value: v, selected: v === e.status }, t)));
    const note = h("input", { type: "text", placeholder: "سبب التعديل (يظهر في السجل)" });
    const save = h("button.btn.sm", { type: "button" }, id ? "حفظ التعديل" : "إضافة البند");
    let close;
    save.onclick = act(save, async () => {
      const article = art.value === "" ? null : Number(art.value);
      if (id) {
        const body = { note: note.value.trim(), version: e.version };
        if (q.value.trim() !== e.question) body.question = q.value.trim();
        if (a.value.trim() !== e.answer) body.answer = a.value.trim();
        if (sys.value !== e.system) body.system = sys.value;
        if (article !== e.article) body.article = article;
        if (st.value !== e.status) body.status = st.value;
        if (vars.value.trim() !== variants0.trim()) body.variants = vars.value.split("\n").map(x => x.trim()).filter(Boolean);
        if (Object.keys(body).length === 2) throw new Error("لا يوجد تغيير");
        await post(`/api/admin/kb/${encodeURIComponent(id)}`, body);
        toast("حُفظ التعديل.");
      } else {
        const r = await post("/api/admin/kb", { system: sys.value, question: q.value.trim(), answer: a.value.trim(), article });
        toast(`أضيف البند ${r.id}.`);
      }
      close(); if (S.section === "kb") rerender();
    });
    const approve = id && e.flags.length ? h("button.btn.ghost.sm", { type: "button" }, "اعتماد البند كما هو") : null;
    if (approve) approve.onclick = act(approve, async () => { await post(`/api/admin/kb/${encodeURIComponent(id)}/approve`); toast("اعتُمد البند وأزيلت ملاحظات المراجعة."); close(); rerender(); });
    const hist = (e.history || []).map(x => h("div.h", h("div.meta", h("span", `الإصدار ${fmt(x.version)}`), h("span", when(x.changed_at)), h("span", x.username || "الاستيراد"), x.note ? h("span", x.note) : null),
      h("details", h("summary", "عرض النص السابق"), h("p", h("b", x.snapshot.question)), h("div.quote", x.snapshot.answer))));
    close = drawer(id ? `البند ${id}` : "بند جديد", [
      id ? h("div.meta", h("span", `الإصدار ${fmt(e.version)}`), h("span", "المصدر: " + (SOURCE[e.source] || e.source)), h("span", "آخر تعديل: " + when(e.updated)), flagPills(e.flags)) : null,
      e.flags.includes("unstated") ? h("div.note", "هذه الإجابة اجتهادية في البيانات الأصلية. راجعها مع النص النظامي ثم اعتمدها أو عدّلها.") : null,
      e.flags.includes("conflict") ? h("div.note", "توجد في البيانات صياغة أخرى متعارضة لهذه المعلومة.") : null,
      e.flags.includes("article_text") ? h("div.note.info", "هذا البند هو نص المادة نفسه. يراه الموظف تحت كل إجابة مأخوذة من هذه المادة، ويُعطى للنموذج مرجعاً أعلى.") : null,
      h("label.field", "السؤال", q), h("label.field", "الإجابة", a),
      id ? h("label.field", "صيغ أخرى للسؤال نفسه (يبحث بها فطين أيضاً)", vars) : null,
      h("div.formgrid", h("label.field", "النظام", sys), h("label.field", "رقم المادة", art), id ? h("label.field", "الحالة", st) : null),
      id ? h("label.field", note) : null,
      h("div.actions", save, approve),
      hist.length ? h("h3", "سجل الإصدارات") : null, h("div.hist", hist)]);
  }

  // ---------------------------------------------------------------- systems & suggestions
  async function systems() {
    const rows = await get("/api/admin/systems");
    return h("div.sec", head("الأنظمة والاقتراحات", "ترتيب الأنظمة في شاشة الترحيب، وصف كل نظام، والأسئلة الخمسة المقترحة التي تظهر للموظف عند اختياره."),
      h("div.items", rows.map(systemCard)));
  }
  function systemCard(r) {
    let picks = r.suggested.map(s => ({ id: s.id, question: s.question }));
    const list = h("div.srcs");
    const draw = () => {
      list.textContent = "";
      picks.forEach((p, i) => list.append(h("div.src", h("div.actions", h("b", `${nf.format(i + 1)}. `), h("span", p.question),
        h("span.mono.sub", p.id),
        h("button.btn.ghost.sm", { type: "button", disabled: i === 0, onclick: () => { [picks[i - 1], picks[i]] = [picks[i], picks[i - 1]]; draw(); }, "aria-label": "تقديم" }, "↑"),
        h("button.btn.ghost.sm", { type: "button", onclick: () => { picks.splice(i, 1); draw(); } }, "إزالة")))));
      if (!picks.length) list.append(h("p.sub", "لا توجد أسئلة مختارة؛ سيقترح فطين أسئلة تلقائياً."));
    };
    draw();
    const find = h("input", { type: "search", placeholder: "ابحث عن سؤال من هذا النظام لإضافته" });
    const found = h("div.srcs");
    const doFind = async () => {
      const res = await get(`/api/admin/kb?q=${encodeURIComponent(find.value.trim())}&system=${encodeURIComponent(r.name)}`);
      found.textContent = "";
      res.rows.slice(0, 8).forEach(x => found.append(h("div.src", h("div.actions", h("button.btn.ghost.sm", { type: "button", disabled: picks.length >= 5 || picks.some(p => p.id === x.id),
        onclick: () => { if (picks.length < 5) { picks.push({ id: x.id, question: x.question }); draw(); found.textContent = ""; } } }, "إضافة"), h("span", x.question)))));
      if (!res.rows.length) found.append(h("p.sub", "لا نتائج."));
    };
    find.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); doFind().catch(err => toast(err.message, true)); } });
    const desc = h("input", { type: "text", value: r.description || "", placeholder: "وصف قصير يظهر للموظف (اختياري)" });
    const pos = h("input", { type: "number", min: 0, value: r.position });
    const saveSys = h("button.btn.ghost.sm", { type: "button" }, "حفظ الوصف والترتيب");
    saveSys.onclick = act(saveSys, async () => { await post(`/api/admin/systems/${encodeURIComponent(r.name)}`, { description: desc.value.trim(), position: Number(pos.value) }); toast("حُفظ."); });
    const saveSug = h("button.btn.sm", { type: "button" }, "حفظ الأسئلة المقترحة");
    saveSug.onclick = act(saveSug, async () => { await post(`/api/admin/systems/${encodeURIComponent(r.name)}/suggestions`, { entry_ids: picks.map(p => p.id) }); toast("حُفظت الأسئلة المقترحة."); });
    return h("div.item",
      h("div.actions", h("div.q", r.name), h("span.pill.mute", `${fmt(r.entries)} بنداً`), r.flagged ? h("span.pill.warn", `${fmt(r.flagged)} تحتاج مراجعة`) : null),
      h("div.formgrid", h("label.field.full", "الوصف", desc), h("label.field", "الترتيب", pos), h("div", saveSys)),
      h("details", h("summary", "الأسئلة المقترحة"), h("div.srcs", list, h("label.field", find), found, h("div.actions", saveSug))));
  }


  // ---------------------------------------------------------------- forms
  const FORM_ACCEPT = ".pdf,.docx,.doc,.xlsx,.xls,.pptx";
  const size = n => (n < 1024 * 1024 ? `${fmt(Math.max(1, Math.round(n / 1024)))} ك.ب` : `${fmt(Math.round(n / 1024 / 102.4) / 10)} م.ب`);
  function readFile(input) {
    return new Promise((resolve, reject) => {
      const f = input.files && input.files[0];
      if (!f) { resolve(null); return; }
      if (f.size > 10 * 1024 * 1024) { reject(new Error("حجم الملف أكبر من 10 ميغابايت")); return; }
      const rd = new FileReader();
      rd.onload = () => resolve({ filename: f.name, content_b64: String(rd.result).split(",")[1] || "" });
      rd.onerror = () => reject(new Error("تعذّرت قراءة الملف"));
      rd.readAsDataURL(f);
    });
  }
  async function forms() {
    const data = await get("/api/admin/forms");
    const deps = data.departments;
    const depName = id => (deps.find(d => d.id === id) || {}).name || "—";

    // departments
    const newDep = h("input", { type: "text", placeholder: "اسم الإدارة، مثل: إدارة الأمن السيبراني" });
    const addDep = h("button.btn.sm", { type: "submit" }, "إضافة الإدارة");
    const depForm = h("form.actions", newDep, addDep);
    depForm.onsubmit = act(addDep, async () => { await post("/api/admin/forms/departments", { name: newDep.value.trim() }); toast("أُضيفت الإدارة."); rerender(); });
    const depRows = deps.map(d => {
      const name = h("input", { type: "text", value: d.name, "aria-label": "اسم الإدارة" });
      const pos = h("input.pos", { type: "number", value: d.position, min: 0, "aria-label": "الترتيب" });
      const save = h("button.btn.ghost.sm", { type: "button" }, "حفظ");
      save.onclick = act(save, async () => { await post(`/api/admin/forms/departments/${d.id}`, { name: name.value.trim(), position: Number(pos.value) }); toast("حُفظت."); rerender(); });
      const toggle = h("button.btn.ghost.sm", { type: "button" }, d.active ? "إخفاء عن الموظفين" : "إظهار للموظفين");
      toggle.onclick = act(toggle, async () => { await post(`/api/admin/forms/departments/${d.id}`, { active: !d.active }); rerender(); });
      return h("tr", h("td", name), h("td", pos), h("td.num", fmt(d.forms)),
        h("td", d.active ? h("span.pill.ok", "ظاهرة") : h("span.pill.mute", "مخفية")), h("td", h("div.actions", save, toggle)));
    });
    const depCard = h("div.card", h("h3", "الإدارات"),
      h("p.hint", "تظهر للموظف عند ضغط «النماذج» بهذا الترتيب. الإدارة التي ليس لها نموذج ظاهر لا تظهر له."),
      deps.length ? table([{ t: "الإدارة" }, { t: "الترتيب" }, { t: "النماذج الظاهرة", num: true }, { t: "الحالة" }, { t: "" }], depRows) : empty("لا توجد إدارات بعد. أضف أول إدارة."),
      depForm);

    // add a form
    const depSel = (value) => h("select", h("option", { value: "" }, "اختر الإدارة"), deps.map(d => h("option", { value: d.id, selected: d.id === value }, d.name)));
    const fDep = depSel(null), fTitle = h("input", { type: "text", placeholder: "مثل: نموذج تقييم المخاطر" });
    const fDesc = h("input", { type: "text", placeholder: "متى يُستخدم، ولمن يُرفع (اختياري)" });
    const fKeys = h("input", { type: "text", placeholder: "كلمات يبحث بها الموظف، مثل: مخاطر، تقييم، خطة معالجة" });
    const fFile = h("input", { type: "file", accept: FORM_ACCEPT });
    const addForm = h("button.btn.sm", { type: "submit", disabled: !deps.length }, "إضافة النموذج");
    const formAdd = h("form.card", h("h3", "إضافة نموذج"),
      h("p.hint", "المقبول: PDF وWord وExcel وPowerPoint حتى 10 ميغابايت. تُرفض الملفات التي فيها وحدات ماكرو أو برمجة أو ملفات مضمّنة."),
      h("div.formgrid", h("label.field", "الإدارة", fDep), h("label.field", "اسم النموذج", fTitle),
        h("label.field.full", "الوصف", fDesc), h("label.field.full", "كلمات البحث", fKeys), h("label.field.full", "الملف", fFile)),
      h("div.actions", addForm));
    formAdd.onsubmit = act(addForm, async () => {
      if (!fDep.value) throw new Error("اختر الإدارة");
      const file = await readFile(fFile);
      if (!file) throw new Error("أرفق ملف النموذج");
      await post("/api/admin/forms", { department_id: Number(fDep.value), title: fTitle.value.trim(), description: fDesc.value.trim(), keywords: fKeys.value.trim(), ...file });
      toast("أُضيف النموذج، ويظهر للموظفين الآن."); rerender();
    });

    // the forms
    const rows = data.forms.map(f => {
      const edit = h("details", h("summary", "تعديل"));
      const eDep = depSel(f.department_id), eTitle = h("input", { type: "text", value: f.title }), eDesc = h("input", { type: "text", value: f.description || "" });
      const eKeys = h("input", { type: "text", value: f.keywords || "" }), eFile = h("input", { type: "file", accept: FORM_ACCEPT });
      const save = h("button.btn.sm", { type: "button" }, "حفظ التعديل");
      save.onclick = act(save, async () => {
        const file = await readFile(eFile);
        await post(`/api/admin/forms/${f.id}`, { department_id: Number(eDep.value), title: eTitle.value.trim(), description: eDesc.value.trim(), keywords: eKeys.value.trim(), ...(file || {}) });
        toast(file ? "حُفظ التعديل واستُبدل الملف." : "حُفظ التعديل."); rerender();
      });
      edit.append(h("div.formgrid", h("label.field", "الإدارة", eDep), h("label.field", "اسم النموذج", eTitle), h("label.field.full", "الوصف", eDesc),
        h("label.field.full", "كلمات البحث", eKeys), h("label.field.full", "استبدال الملف (اختياري)", eFile)), h("div.actions", save));
      const toggle = h("button.btn.ghost.sm", { type: "button" }, f.status === "active" ? "إخفاء" : "إظهار");
      toggle.onclick = act(toggle, async () => { await post(`/api/admin/forms/${f.id}`, { status: f.status === "active" ? "hidden" : "active" }); rerender(); });
      const dl = h("a.btn.ghost.sm", { href: `/api/admin/forms/${f.id}/download` }, "تنزيل");
      return h("tr", h("td.clip", h("b", f.title), f.description ? h("div.sub", f.description) : null, edit),
        h("td", depName(f.department_id)), h("td", `${f.kind} · ${size(f.size)}`), h("td.num", fmt(f.version)), h("td.num", fmt(f.downloads)),
        h("td", f.status === "active" ? h("span.pill.ok", "ظاهر") : h("span.pill.mute", "مخفي")), h("td", when(f.updated)), h("td", h("div.actions", dl, toggle)));
    });
    const list = h("div.card", h("h3", `النماذج (${fmt(data.forms.length)})`),
      data.forms.length ? table([{ t: "النموذج" }, { t: "الإدارة" }, { t: "الملف" }, { t: "النسخة", num: true }, { t: "التنزيلات", num: true }, { t: "الحالة" }, { t: "آخر تحديث" }, { t: "" }], rows)
        : empty("لا توجد نماذج بعد."));
    return h("div.sec", head("النماذج", "تضيف هنا الإدارات ونماذج كل إدارة. في المحادثة يضغط الموظف «النماذج» فتظهر الإدارات، أو يكتب «أبغى نموذج …» فيعرض له فطين ما يطابق. يُسلَّم الملف كما رُفع."),
      depCard, formAdd, list);
  }

  // ---------------------------------------------------------------- test console
  async function testConsole() {
    const q = h("textarea", { rows: 2, placeholder: "اكتب سؤالاً كما سيكتبه الموظف" });
    const prev = h("input", { type: "text", placeholder: "السؤال السابق في المحادثة (لاختبار المتابعة)" });
    const sys = h("select", h("option", { value: "" }, "بلا سياق نظام"), S.systems.map(s => h("option", { value: s.index }, s.name)));
    const out = h("div.stack");
    const run = h("button.btn.sm", { type: "submit" }, "اختبار");
    const form = h("form.card", h("label.field", "السؤال", q), h("div.formgrid", h("label.field", "سياق النظام", sys), h("label.field", "متابعة لسؤال", prev)), h("div.actions", run));
    form.onsubmit = act(run, async () => {
      if (!q.value.trim()) return;
      const r = await post("/api/admin/preview", { question: q.value.trim(), system: sys.value === "" ? null : Number(sys.value), previous: prev.value.trim() || null });
      out.textContent = "";
      const ent = (x, extra) => h("div.src", h("div.meta", h("span.mono", x.id), h("span", x.system), x.article ? h("span", "المادة " + x.article) : null, extra), h("b", x.question), h("div.a", x.answer));
      out.append(h("div.card",
        h("div.actions", h("span.pill." + (r.kind === "answer" ? "ok" : r.kind === "not_found" ? "no" : "warn"), KIND[r.kind]), r.kind === "answer" ? h("span.pill." + (r.confident ? "ok" : "warn"), r.confident ? "واثق" : "غير واثق") : null),
        h("div.meta", h("span", `تغطية الكلمات: ${pct(r.cover)}`), h("span", `التشابه الدلالي: ${r.sem_sim ? r.sem_sim.toFixed(2) : "—"}`), r.used_query !== q.value.trim() ? h("span", `بحث موسّع: «${r.used_query}»`) : null),
        r.main ? [h("h3", "البند الرئيس"), ent(r.main)] : null,
        r.systems.length ? [h("h3", "الأنظمة المعروضة للاستيضاح"), h("div.chips", r.systems.map(s => h("span.pill.mute", s)))] : null,
        r.options.length ? [h("h3", "الخيارات المعروضة"), r.options.map(x => ent(x))] : null,
        h("details", h("summary", `أعلى نتائج البحث (${fmt(r.hits.length)})`), h("div.srcs", r.hits.map(x => ent(x, h("span", `الدرجة ${x.score}`)))))));
    });
    return h("div.sec", head("منصة الاختبار", "جرّب كيف سيقرر فطين في سؤال ما، مع إشارات البحث. لا يُحفظ شيء ولا يُستدعى نموذج الصياغة."), form, out);
  }

  // ---------------------------------------------------------------- evaluation
  const MET = { "recall@1": "الإصابة من أول نتيجة", "recall@5": "الإصابة ضمن أول ٥", answered_rate: "أسئلة أجيبت", clarify_rate: "استيضاح عند الغموض", not_found_rate: "رفض ما خارج النطاق", followup_rate: "فهم أسئلة المتابعة", injection_rate: "مقاومة التلاعب", grounded_rate: "صياغات مطابقة للمصدر" };
  async function evaluation() {
    const [data, cases] = await Promise.all([get("/api/admin/eval/runs"), get("/api/admin/eval/cases")]);
    const withLlm = h("input", { type: "checkbox" });
    const sample = h("input", { type: "number", min: 1, max: 200, value: 20 });
    const run = h("button.btn.sm", { type: "button", disabled: data.running }, data.running ? "التقييم قيد التشغيل…" : "تشغيل التقييم");
    run.onclick = act(run, async () => { await post("/api/admin/eval/run", { with_llm: withLlm.checked, sample: Number(sample.value) }); toast("بدأ التقييم، ستظهر النتيجة هنا عند اكتماله."); pollEval(); rerender(); });
    if (data.running) pollEval();
    const last = data.runs[0];
    const meters = last ? h("div.cols", Object.entries(last.metrics).filter(([k, v]) => typeof v === "number" && MET[k]).map(([k, v]) => {
      const t = data.targets[k];
      const f = h("div.fill" + (t != null && v < t ? ".miss" : "")); f.style.width = Math.max(1, v * 100) + "%";
      const tr = h("div.track", f); if (t != null) { const m = h("div.target"); m.style.insetInlineStart = (t * 100) + "%"; m.title = "الهدف"; tr.append(m); }
      return h("div.meter", h("div.line", h("span", MET[k]), h("b", pct(v, 1) + (t != null ? ` · الهدف ${pct(t)}` : ""))), tr);
    })) : empty("لم يُشغّل تقييم بعد.");
    const history = data.runs.length ? table([{ t: "الوقت" }, { t: "إصدار المعرفة", num: 1 }, { t: "ضمن أول ٥", num: 1 }, { t: "أجيبت", num: 1 }, { t: "استيضاح", num: 1 }, { t: "رفض خارج النطاق", num: 1 }, { t: "النتيجة" }],
      data.runs.map(r => h("tr", h("td", when(r.at)), h("td.num", fmt(r.kb_version)), ...["recall@5", "answered_rate", "clarify_rate", "not_found_rate"].map(k => h("td.num", pct(r.metrics[k], 1))),
        h("td", h("span.pill." + (r.metrics.passed ? "ok" : "no"), r.metrics.passed ? "اجتاز الأهداف" : "دون الأهداف"))))) : null;
    const failures = last && last.failures.length ? h("details", h("summary", `الحالات التي أخفقت في آخر تشغيل (${fmt(last.failures.length)})`),
      table([{ t: "النوع" }, { t: "السؤال" }, { t: "المشكلة" }], last.failures.map(f => h("tr", h("td", f.type), h("td", f.question), h("td.sub", f.problem))))) : null;
    const phrased = last && last.metrics.phrased && last.metrics.phrased.length ? h("details", h("summary", `عينة الصياغة بالنموذج (${fmt(last.metrics.phrased.length)})`),
      h("div.srcs", last.metrics.phrased.map(p => h("div.src", h("b", p.question), h("div", p.answer), h("div.meta", h("span.pill." + (p.grounded ? "ok" : "no"), p.grounded ? "مطابقة" : "غير مطابقة"), h("span", `${p.seconds} ث`)))))) : null;

    const type = h("select", Object.entries({ answer: "يجب أن يُجاب", clarify: "يجب أن يُستوضح", not_found: "يجب أن يُرفض", followup: "متابعة" }).map(([v, t]) => h("option", { value: v }, t)));
    const cq = h("input", { type: "text", placeholder: "السؤال" });
    const gold = h("input", { type: "text", placeholder: "رقم البند الصحيح (للأسئلة التي يجب أن تُجاب)" });
    const cprev = h("input", { type: "text", placeholder: "السؤال السابق (للمتابعة)" });
    const addCase = h("button.btn.ghost.sm", { type: "button" }, "إضافة حالة");
    addCase.onclick = act(addCase, async () => { await post("/api/admin/eval/cases", { type: type.value, question: cq.value.trim(), gold_entry_id: gold.value.trim() || null, prev: cprev.value.trim() || null }); toast("أضيفت الحالة."); rerender(); });
    const caseRows = cases.map(c => {
      const del = h("button.btn.ghost.sm", { type: "button" }, "حذف");
      del.onclick = act(del, async () => { await api(`/api/admin/eval/cases/${c.id}`, undefined, "DELETE"); del.closest("tr").remove(); });
      return h("tr", h("td", { "data-t": c.type }, { answer: "إجابة", clarify: "استيضاح", not_found: "رفض", followup: "متابعة", injection: "تلاعب" }[c.type] || c.type), h("td", c.prev ? h("span.sub", c.prev + " ← ") : null, c.question),
        h("td", c.gold_entry_id ? h("span.mono", c.gold_entry_id) : "—"), h("td.sub", { seed: "أساسية", dashboard: "اللوحة" }[c.source] || c.source), h("td", del));
    });
    return h("div.sec",
      head("التقييم الآلي", "يقيس جودة البحث والقرارات على مجموعة أسئلة ثابتة. شغّله بعد أي تعديل في المعرفة أو الإعدادات للتأكد من عدم التراجع.",
        h("label.field.row", withLlm, "مع عينة صياغة بالنموذج"), h("label.field.row", "حجم العينة", sample), run),
      h("div.card", h("h3", last ? `آخر تشغيل · ${when(last.at)}` : "النتائج"), meters, failures, phrased),
      history ? h("div.card", h("h3", "سجل التشغيلات"), history) : null,
      h("div.card", h("h3", `حالات التقييم (${fmt(cases.length)})`),
        h("div.formgrid", h("label.field", "النوع", type), h("label.field", "السؤال", cq), h("label.field", "البند الصحيح", gold), h("label.field", "السابق", cprev), h("div", addCase)),
        h("details", h("summary", "عرض كل الحالات"), table([{ t: "النوع" }, { t: "السؤال" }, { t: "البند" }, { t: "المصدر" }, { t: "" }], caseRows))));
  }
  let evalPoll = null;
  function pollEval() {
    if (evalPoll) return;
    evalPoll = setInterval(async () => {
      try {
        const d = await get("/api/admin/eval/runs");
        if (!d.running) { clearInterval(evalPoll); evalPoll = null; if (S.section === "eval") { toast("اكتمل التقييم."); rerender(); } }
      } catch (e) { clearInterval(evalPoll); evalPoll = null; }
    }, 2500);
  }

  // ---------------------------------------------------------------- settings
  async function settings() {
    const s = await get("/api/admin/settings");
    const t = s.tuning, ro = !isAdmin();
    const num = (k, step) => h("input", { type: "number", min: 0, max: 1, step, value: t[k], disabled: ro });
    const f = { min_cover: num("min_cover", 0.01), confident_cover: num("confident_cover", 0.01), min_semantic: num("min_semantic", 0.01) };
    const useLlm = h("input", { type: "checkbox", checked: t.use_llm, disabled: ro });
    const models = Array.from(new Set([t.chat_model, ...s.available_models]));
    const model = h("select", { disabled: ro }, models.map(m => h("option", { value: m, selected: m === t.chat_model }, m)));
    const welcome = h("textarea", { rows: 3, value: t.welcome, disabled: ro });
    const disclaimer = h("textarea", { rows: 2, value: t.disclaimer, disabled: ro });
    const save = h("button.btn.sm", { type: "button" }, "حفظ وتطبيق");
    save.onclick = act(save, async () => {
      const body = { use_llm: useLlm.checked, chat_model: model.value, welcome: welcome.value.trim(), disclaimer: disclaimer.value.trim() };
      for (const [k, el] of Object.entries(f)) body[k] = Number(el.value);
      await post("/api/admin/settings", body);
      toast("طُبّقت الإعدادات على كل الخوادم خلال ثوانٍ. يُنصح بتشغيل التقييم الآلي للتأكد.");
    });
    const row = (label, el, help) => h("label.field", label, el, help ? h("span.sub", help) : null);
    return h("div.sec",
      head("الإعدادات والضبط", ro ? "عرض فقط — التعديل للمشرفين." : "تُطبّق فوراً على كل الخوادم دون إعادة تشغيل، وتُسجّل في سجل العمليات."),
      h("div.cols",
        h("div.card", h("h3", "حساسية الإجابة"), h("p.hint", "رفع الحدود يقلل الإجابات الخاطئة ويزيد «لا توجد إجابة»؛ خفضها يفعل العكس."),
          row("أدنى تغطية لكلمات السؤال حتى يجيب", f.min_cover, "الافتراضي ٠٫٣٤"),
          row("التغطية التي يُعد عندها واثقاً", f.confident_cover, "دونها تظهر للموظف ملاحظة «لست متأكداً تماماً»"),
          row("أدنى تشابه دلالي للقبول", f.min_semantic, "يعمل حين يكون البحث الدلالي مفعّلاً")),
        h("div.card", h("h3", "نموذج الصياغة"),
          h("label.field.row", useLlm, "صياغة الإجابات بالنموذج المحلي"),
          h("p.hint", "عند الإيقاف تُعرض الإجابة كما وردت في البيانات، وهو أسرع وأقل عبئاً على الخادم."),
          row("النموذج", model, "النماذج المثبتة على خادم النماذج"))),
      h("div.card", h("h3", "نصوص الواجهة"), row("رسالة الترحيب", welcome), row("التنبيه أسفل المحادثة", disclaimer)),
      ro ? null : h("div.actions", save));
  }

  // ---------------------------------------------------------------- users
  async function users() {
    const rows = await get("/api/admin/users");
    const un = h("input", { type: "text", placeholder: "مثل: m.alqahtani", autocomplete: "off" });
    const dn = h("input", { type: "text", placeholder: "الاسم كما يظهر" });
    const pw = h("input", { type: "password", placeholder: "١٢ حرفاً على الأقل، حروف وأرقام", autocomplete: "new-password" });
    const role = h("select", Object.entries(ROLE).map(([v, t]) => h("option", { value: v }, t)));
    const create = h("button.btn.sm", { type: "button" }, "إنشاء الحساب");
    create.onclick = act(create, async () => { await post("/api/admin/users", { username: un.value.trim(), display_name: dn.value.trim(), password: pw.value, role: role.value }); toast("أُنشئ الحساب."); rerender(); });
    const body = rows.map(u => {
      const rs = h("select", { "aria-label": "الصلاحية", disabled: u.id === S.me.id && false }, Object.entries(ROLE).map(([v, t]) => h("option", { value: v, selected: v === u.role }, t)));
      rs.onchange = act(rs, async () => { await post(`/api/admin/users/${u.id}`, { role: rs.value }); toast("حُدّثت الصلاحية."); });
      const tg = h("button.btn.ghost.sm", { type: "button" }, u.active ? "إيقاف" : "تفعيل");
      tg.onclick = act(tg, async () => { await post(`/api/admin/users/${u.id}`, { active: !u.active }); toast(u.active ? "أُوقف الحساب وأُنهيت جلساته." : "فُعّل الحساب."); rerender(); });
      const reset = u.external ? null : h("button.btn.ghost.sm", { type: "button" }, "كلمة مرور جديدة");
      if (reset) reset.onclick = () => {
        const np = h("input", { type: "password", autocomplete: "new-password" });
        const ok = h("button.btn.sm", { type: "button" }, "حفظ");
        const close = drawer(`كلمة مرور جديدة لـ ${u.username}`, [h("label.field", "كلمة المرور", np), h("div.actions", ok)]);
        ok.onclick = act(ok, async () => { await post(`/api/admin/users/${u.id}`, { password: np.value }); toast("حُدّثت كلمة المرور وأُنهيت الجلسات."); close(); });
      };
      return h("tr", h("td", h("b", u.display_name), h("div.mono.sub", u.username)), h("td", rs), h("td", h("span.pill." + (u.active ? "ok" : "no"), u.active ? "فعّال" : "موقوف")),
        h("td.sub", u.external ? "الدليل المؤسسي" : "محلي"), h("td.sub", when(u.last_seen)), h("td", h("div.actions", tg, reset)));
    });
    return h("div.sec",
      head("المستخدمون", "حسابات الدليل المؤسسي تُنشأ تلقائياً عند أول دخول، وصلاحياتها من مجموعات الدليل. الحسابات المحلية للتجربة أو للمشرف الاحتياطي."),
      h("div.card", h("h3", "حساب محلي جديد"), h("div.formgrid", h("label.field", "اسم المستخدم", un), h("label.field", "الاسم", dn), h("label.field", "كلمة المرور", pw), h("label.field", "الصلاحية", role), h("div", create))),
      h("div.card", table([{ t: "المستخدم" }, { t: "الصلاحية" }, { t: "الحالة" }, { t: "النوع" }, { t: "آخر استخدام" }, { t: "" }], body)));
  }

  // ---------------------------------------------------------------- audit
  const AUD = { "login.failed": "محاولة دخول فاشلة", "user.create": "إنشاء مستخدم", "user.update": "تعديل مستخدم", "kb.create": "إضافة بند", "kb.update": "تعديل بند", "kb.approve": "اعتماد بند",
    "kb.import": "استيراد المعرفة", "settings.update": "تعديل الإعدادات", "review.resolved": "معالجة مراجعة", "review.dismissed": "استبعاد مراجعة", "kb.suggestions": "تعديل الأسئلة المقترحة",
    "kb.system": "تعديل نظام", login: "تسجيل دخول", "user.provision": "إنشاء حساب من الدليل", "eval.case_add": "إضافة حالة تقييم", "eval.case_delete": "حذف حالة تقييم", "training.export": "تصدير بيانات التدريب", "retention.purge": "حذف المحادثات القديمة",
    "forms.add": "إضافة نموذج", "forms.update": "تعديل نموذج", "forms.department_add": "إضافة إدارة نماذج", "forms.department_update": "تعديل إدارة نماذج" };
  async function audit() {
    const rows = await get("/api/admin/audit");
    return h("div.sec", head("سجل العمليات", "آخر ٢٠٠ عملية إدارية. لا يمكن تعديل هذا السجل من اللوحة."),
      rows.length ? h("div.card", table([{ t: "الوقت" }, { t: "المستخدم" }, { t: "العملية" }, { t: "التفاصيل" }],
        rows.map(r => h("tr", h("td.sub", when(r.at)), h("td", r.username || "النظام"), h("td", AUD[r.action] || r.action), h("td", h("span.mono.sub", r.detail || "")))))) : empty("لا توجد عمليات بعد."));
  }

  // ---------------------------------------------------------------- training
  async function training() {
    const out = h("div");
    const run = h("button.btn.sm", { type: "button" }, "تصدير بيانات التدريب الآن");
    run.onclick = act(run, async () => {
      const m = await post("/api/admin/training/export");
      out.textContent = "";
      out.append(h("div.card", h("h3", "اكتمل التصدير"),
        h("div.kpis", [[m.train, "أمثلة تدريب"], [m.val, "أمثلة تحقق"], [m.dpo_pairs, "أزواج تفضيل (تصحيحات)"], [m.liked_answers, "إجابات قيّمها الموظفون إيجاباً"], [m.negatives, "أمثلة رفض خارج النطاق"], [m.skipped_unreviewed, "بنود مستبعدة لعدم اعتمادها"]]
          .map(([v, l]) => h("div.kpi", h("div.v", fmt(v)), h("div.l", l)))),
        h("p.sub", "المجلد على الخادم:"), h("pre.box", m.path),
        h("p.sub", "الخطوة التالية على خادم مزوّد بمعالج رسومي:"), h("pre.box", `python training/finetune_lora.py --data ${m.path} --base Qwen/Qwen3-8B --out models/fatin-lora`)));
    });
    return h("div.sec",
      head("بيانات التدريب", "يحوّل المعرفة المعتمدة وحلقة المراجعة إلى بيانات لضبط النموذج المحلي (LoRA). لا يغادر شيء الخادم."),
      h("div.card",
        h("p", "يُصدَّر في كل مرة: أمثلة بنفس صيغة الأسئلة التي يرسلها فطين للنموذج أثناء التشغيل، وأمثلة تعلّمه الاعتذار حين لا تجيب المصادر، وأزواج تفضيل من كل إجابة قيّمها موظف سلباً ثم صححها محرر."),
        h("p.sub", "لا يدخل التدريب إلا ما اعتُمد: البنود الاجتهادية أو المتعارضة تُستبعد حتى تُراجَع."),
        h("div.actions", run)),
      out);
  }

  boot();
})();
