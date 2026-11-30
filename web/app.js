"use strict";
// Fatin employee chat. A conversation in bubbles: the welcome (topics, calculators, the questions people
// ask most), streamed answers with their source, visible stages while Fatin works, and a stop that really
// stops. Inside the portal it runs in a side window (?embed=1) whose controls talk to embed.js.
(() => {
  const $ = id => document.getElementById(id);
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const nf = new Intl.NumberFormat("ar-SA-u-nu-latn");
  const fmt = n => nf.format(n);
  const clock = () => new Date().toLocaleTimeString("ar-SA-u-nu-latn", { hour: "numeric", minute: "2-digit" });
  const CALC_KEY = "__calc", FORMS_KEY = "__forms";
  const EMBED = new URLSearchParams(location.search).get("embed") === "1";
  const state = { me: null, systems: [], starters: null, reasons: [], ctx: null, conv: null, answers: 0, askedXp: false,
    run: null, topic: null, welcome: null, calcs: [], forms: [] };

  const ICON = {
    up: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 11v9H4v-9h3zM7 11l4-8a2 2 0 0 1 2 2v4h5.5a2 2 0 0 1 2 2.3l-1.3 7A2 2 0 0 1 17.2 20H7"/></svg>',
    down: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M17 13V4h3v9h-3zM17 13l-4 8a2 2 0 0 1-2-2v-4H5.5a2 2 0 0 1-2-2.3l1.3-7A2 2 0 0 1 6.8 4H17"/></svg>',
    copy: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/></svg>',
    doc: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z"/><path d="M14 3v5h5M8.5 13h7M8.5 17h5"/></svg>',
    chevron: '<svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>',
    check: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12l5 5 9-10"/></svg>',
    go: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg>',
    send: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 12H5M11 6l-6 6 6 6"/></svg>',
    calendar: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="5" width="16" height="15" rx="2"/><path d="M8 3v4M16 3v4M4 10h16"/></svg>',
    rise: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 15l6-6 6 6M6 20l6-6 6 6"/></svg>',
    wallet: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="6" width="18" height="12" rx="2"/><circle cx="12" cy="12" r="2.5"/></svg>',
    scale: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v16M6 20h12M5 8h14M5 8l-2 6a3 3 0 0 0 4 0zM19 8l-2 6a3 3 0 0 0 4 0z"/></svg>',
    arrow: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9h14l-3-3M20 15H6l3 3"/></svg>',
    clock: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/></svg>',
    person: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="3.5"/><path d="M5 20a7 7 0 0 1 14 0"/></svg>',
    screen: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg>',
    shield: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l7 3v5c0 4.5-3 8.3-7 10-4-1.7-7-5.5-7-10V6z"/><path d="M9 12l2 2 4-4"/></svg>',
    form: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4h6a1 1 0 0 1 1 1v1H8V5a1 1 0 0 1 1-1z"/><path d="M8 5H6a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-2M8.5 11h7M8.5 15h7M8.5 19h4"/></svg>',
    download: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v11M7 10l5 5 5-5M5 20h14"/></svg>',
    calc: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="3" width="14" height="18" rx="2"/><path d="M8 7h8M8.5 11h1M11.5 11h1M14.5 11h1M8.5 14.5h1M11.5 14.5h1M14.5 14.5h1M8.5 18h1M11.5 18h4"/></svg>',
    expand: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7"/></svg>',
    collapse: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 4l-6 6M14 5v5h5M4 20l6-6M10 19v-5H5"/></svg>',
  };
  const svg = name => { const s = el("span"); s.innerHTML = ICON[name]; return s.firstChild; };
  const store = {   // per-browser conveniences; the page works without them
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private window */ } },
  };
  const tell = (type, extra) => { if (EMBED && window.parent !== window) window.parent.postMessage({ source: "fatin", type, ...extra }, "*"); };

  async function api(path, body, signal) {
    const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json", "X-Fatin": "1" }, body: JSON.stringify(body) };
    const r = await fetch(path, { credentials: "same-origin", signal, ...opt });
    if (!r.ok) {
      let d = ""; try { d = (await r.json()).detail; } catch (e) { /* not json */ }
      const err = new Error(typeof d === "string" && d ? d : "تعذّر الاتصال بفطين. تحقق من الشبكة ثم أعد المحاولة."); err.status = r.status; throw err;
    }
    return r;
  }

  // ---------- start ----------
  function show(view) { $("view-login").hidden = view !== "login"; $("view-app").hidden = view === "login"; }

  async function boot() {
    if (EMBED) { document.body.classList.add("embedded"); $("btn-min").hidden = false; $("btn-wide").hidden = false; }
    try { state.me = await (await api("/api/me")).json(); } catch (e) { state.me = { authenticated: false, error: e.message }; }
    if (state.me.disclaimer) $("disclaim").textContent = state.me.disclaimer;
    if (!state.me.authenticated) {
      if (state.me.public) { fatal(state.me.error || "تعذّر فتح فطين الآن. أعد تحميل الصفحة بعد قليل."); return; }
      if (state.me.auth === "ldap") $("login-hint").textContent = "سجّل الدخول باسم المستخدم وكلمة المرور الخاصين بشبكة الجهة.";
      show("login"); $("login-user").focus(); return;
    }
    let s;
    try { s = await (await api("/api/systems")).json(); } catch (e) { fatal(e.message); return; }
    state.systems = s.systems; state.reasons = s.reasons || []; state.starters = s.starters || {};
    const visitor = state.me.role === "visitor";
    $("who").textContent = visitor || EMBED ? "" : (state.me.display_name || "");
    $("btn-logout").hidden = visitor || EMBED;
    $("btn-admin").hidden = EMBED || !["editor", "admin"].includes(state.me.role);
    try { state.calcs = (await (await api("/api/calculators")).json()).calculators || []; } catch (e) { state.calcs = []; }
    try { state.forms = (await (await api("/api/forms")).json()).departments || []; } catch (e) { state.forms = []; }
    renderContextList();
    show("chat");
    newConversation();
  }

  function fatal(text) {
    show("chat"); setStatus("off");
    $("log-inner").textContent = "";
    const { bubble } = botMsg();
    bubble.append(el("p", "lead-text", text));
    const again = el("button", "btn quiet", "إعادة المحاولة"); again.type = "button"; again.onclick = () => location.reload();
    bubble.append(again);
  }

  $("login-form").addEventListener("submit", async e => {
    e.preventDefault();
    $("login-err").textContent = "";
    try {
      await api("/api/login", { username: $("login-user").value, password: $("login-pass").value });
      $("login-pass").value = "";
      boot();
    } catch (err) { $("login-err").textContent = err.message; }
  });
  $("btn-logout").onclick = async () => { try { await api("/api/logout", {}); } catch (e) { /* signed out anyway */ } location.reload(); };
  $("btn-new").onclick = () => newConversation();
  $("btn-print").onclick = () => {
    const d = $("print-date");
    if (d) d.textContent = new Date().toLocaleString("ar-SA");
    window.print();   // the browser's print dialog saves the conversation as PDF — works fully offline
  };
  $("btn-min").onclick = () => tell("minimize");
  $("btn-wide").onclick = () => { const on = $("btn-wide").getAttribute("aria-pressed") !== "true"; wide(on); tell("wide", { on }); };
  function wide(on) {
    const b = $("btn-wide"), label = on ? "إرجاع النافذة إلى حجمها" : "توسيع النافذة";
    b.setAttribute("aria-pressed", String(on)); b.setAttribute("aria-label", label); b.title = label;
    b.textContent = ""; b.append(svg(on ? "collapse" : "expand"));
  }
  // the line under Fatin's name says what he is doing
  function setStatus(mode) {
    $("status-text").textContent = { idle: "متصل الآن", busy: "يكتب الآن…", off: "تعذّر الاتصال" }[mode];
    $("status-dots").hidden = mode !== "busy"; $("online").hidden = mode !== "idle";
  }

  // ---------- system to search in: chosen by the employee only, never set by an answer ----------
  function renderContextList() {
    const list = $("ctx-list"); list.textContent = "";
    const add = (index, name) => {
      const li = el("li", null, name); li.setAttribute("role", "option"); li.dataset.s = index == null ? "" : index; li.tabIndex = -1;
      li.onclick = () => { closeList(true); setCtx(index); };
      list.append(li);
    };
    add(null, "كل الأنظمة");
    state.systems.forEach(s => add(s.index, s.name));
  }
  function setCtx(s) {
    state.ctx = s;
    const chosen = s != null;
    $("ctx-chip").hidden = !chosen; $("ctx-btn").hidden = chosen;
    if (chosen) { $("ctx-name").textContent = state.systems[s].name; $("ctx-chip").title = `ابحث أولاً في: ${state.systems[s].name}`; }
    $("ctx-list").querySelectorAll("li").forEach(li => li.setAttribute("aria-selected", String(li.dataset.s === (chosen ? String(s) : ""))));
  }
  function openList() {
    $("ctx-list").hidden = false; $("ctx-btn").setAttribute("aria-expanded", "true");
    const cur = $("ctx-list").querySelector('[aria-selected="true"]') || $("ctx-list").firstChild; cur.focus();
  }
  function closeList(focusQ) { $("ctx-list").hidden = true; $("ctx-btn").setAttribute("aria-expanded", "false"); if (focusQ) $("q").focus(); }
  $("ctx-btn").onclick = () => ($("ctx-list").hidden ? openList() : closeList());
  $("ctx-clear").onclick = () => { setCtx(null); $("q").focus(); };
  $("ctx-list").addEventListener("keydown", e => {
    const items = [...$("ctx-list").children], i = items.indexOf(document.activeElement);
    if (e.key === "ArrowDown") { e.preventDefault(); (items[i + 1] || items[0]).focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); (items[i - 1] || items[items.length - 1]).focus(); }
    else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); document.activeElement.click(); }
    else if (e.key === "Escape" || e.key === "Tab") { closeList(); $("ctx-btn").focus(); }
  });
  document.addEventListener("click", e => { if (!e.target.closest(".ctx-wrap, .ctx-list")) closeList(); });

  // ---------- messages ----------
  function scrollEnd() { const l = $("log"); l.scrollTop = l.scrollHeight; }
  function botMsg() {
    const m = el("div", "msg bot"), a = el("div", "avatar"); a.setAttribute("aria-hidden", "true");
    const img = el("img"); img.src = "/static/brand/fatin-96.png"; img.alt = ""; img.width = 32; img.height = 32; a.append(img);
    const stack = el("div", "stack"), bubble = el("div", "bubble");
    stack.append(bubble); m.append(a, stack);
    $("log-inner").append(m); scrollEnd();
    return { m, stack, bubble };
  }
  function userMsg(text) {
    const m = el("div", "msg user"), stack = el("div", "stack");
    stack.append(el("div", "bubble", text), el("div", "stamp", clock()));
    m.append(stack); $("log-inner").append(m); scrollEnd();
  }
  function quick(items, onPick) {
    const box = el("div", "quick");
    items.forEach(q => { const b = el("button", null, q.question || q.q); b.type = "button"; b.onclick = () => onPick(q); box.append(b); });
    return box;
  }

  // ---------- welcome ----------
  function newConversation() {
    stopRun(true);
    state.conv = null; state.answers = 0; state.askedXp = false; state.topic = null;
    setCtx(null);
    $("log-inner").textContent = "";
    $("log-inner").classList.add("fresh");
    state.welcome = welcome();
    $("log-inner").append(state.welcome);
    $("log").scrollTop = 0;
    $("q").focus();
  }

  function welcome() {
    const w = el("section", "welcome"); w.setAttribute("aria-label", "الترحيب");
    const hero = el("div", "hero"), pic = el("img", "hero-pic"), say = el("div", "hero-say");
    pic.src = "/static/brand/fatin-bust.png"; pic.alt = ""; pic.width = 150; pic.height = 162;
    say.append(el("h2", null, "السلام عليكم، أنا فطين"), el("p", null, (state.me && state.me.welcome) || "أجيبك عن أنظمة المديرية ولوائحها، وأذكر لك المادة ونصها."));
    hero.append(pic, say, el("span", "bot-tag", "مساعد آلي"));
    w.append(hero);
    const qbox = el("div", "qbox");
    if ((state.starters.topics || []).length || state.calcs.length || state.forms.length) {
      const t = el("section", "pick"); t.setAttribute("aria-labelledby", "pick-title");
      const h = el("h2", "block-title", "اختر موضوعاً"); h.id = "pick-title";
      t.append(h, topicChips(key => { state.topic = state.topic === key ? null : key; markTopics(w); renderQuestions(qbox); }));
      w.append(t);
    }
    w.append(qbox);
    renderQuestions(qbox);
    return w;
  }

  // topics as chips; the calculators sit among them when any is available
  function topicChips(onPick) {
    const box = el("div", "chipset");
    const chip = (key, name, icon) => {
      const b = el("button", "chip"); b.type = "button"; b.dataset.topic = key; b.setAttribute("aria-pressed", "false");
      b.append(svg(icon in ICON ? icon : "doc"), el("span", null, name)); b.onclick = () => onPick(key);
      return b;
    };
    (state.starters.topics || []).forEach(t => box.append(chip(t.key, t.name, t.icon)));
    if (state.calcs.length) { const c = chip(CALC_KEY, "الحاسبات", "calc"); c.classList.add("strong"); box.append(c); }
    if (state.forms.length) { const f = chip(FORMS_KEY, "النماذج", "form"); f.classList.add("strong"); f.removeAttribute("aria-pressed"); f.onclick = openForms; box.append(f); }
    return box;
  }
  function markTopics(root) { root.querySelectorAll(".chipset .chip").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.topic === state.topic))); }

  // the welcome's few questions: the employee's own category first (it comes from the portal), then the others in turn
  function questionsFor(topic) {
    const q = state.starters.questions || {};
    const seen = new Set(), out = [];
    const take = (list, max) => (list || []).forEach(x => { if (!seen.has(x.id) && out.length < max) { seen.add(x.id); out.push(x); } });
    if (!topic) {
      const top = state.starters.top || {}, keys = Object.keys(top), cat = state.me && state.me.category;
      if (cat && top[cat]) take(top[cat], 4);
      for (let i = 0; out.length < 4 && i < 6; i++) keys.forEach(k => take([(top[k] || [])[i]].filter(Boolean), 4));
      return out;
    }
    take((q.all || {})[topic], 6);
    Object.keys(q).filter(k => k !== "all").forEach(k => take((q[k] || {})[topic], 6));
    return out;
  }

  function renderQuestions(box) {
    box.textContent = "";
    const calcs = state.topic === CALC_KEY;
    const topic = (state.starters.topics || []).find(t => t.key === state.topic);
    const card = el("div", "qcard");
    const head = el("h2", "qhead", calcs ? "احسبها بنفسك" : topic ? topic.name : "أسئلة يكثر طرحها");
    if (topic || calcs) {
      const back = el("button", null, "كل الأسئلة"); back.type = "button";
      back.onclick = () => { state.topic = null; markTopics(box.closest(".welcome, .bubble") || document); renderQuestions(box); };
      head.append(back);
    }
    card.append(head);
    const row = (cls, parts, onClick) => {
      const b = el("button", cls); b.type = "button"; b.append(...parts);
      const go = svg("go"); go.classList.add("go"); b.append(go); b.onclick = onClick; card.append(b);
    };
    if (calcs) {
      state.calcs.forEach(c => {
        const ic = el("span", "tile-ic"); ic.append(svg(c.icon in ICON ? c.icon : "calc"));
        const t = el("span", "qtext"); t.append(el("b", null, c.title), el("small", null, c.blurb));
        row("qrow calc", [ic, t], () => openCalc(c.key));
      });
    } else {
      const qs = questionsFor(state.topic);
      if (!qs.length) card.append(el("div", "empty-q", "لا توجد أسئلة جاهزة لهذا الموضوع بعد. اكتب سؤالك وسأبحث لك."));
      qs.forEach(x => { const ic = svg("doc"); ic.classList.add("qic"); row("qrow", [ic, el("span", "qtext", x.q)], () => ask(x.q, { entryId: x.id })); });
    }
    box.append(card);
  }

  function topicsMessage() {
    const { bubble, stack } = botMsg();
    stack.classList.add("full");
    bubble.append(el("p", "lead-text", "اختر موضوعاً وأقترح عليك أسئلته:"));
    const box = el("div", "qbox");
    bubble.append(topicChips(key => { state.topic = key; markTopics(bubble); renderQuestions(box); scrollEnd(); }), box);
    scrollEnd();
  }

  // ---------- forms: the departments, then each department's forms to download ----------
  const kb = n => (n < 1024 * 1024 ? `${fmt(Math.max(1, Math.round(n / 1024)))} ك.ب` : `${fmt(Math.round(n / 1024 / 102.4) / 10)} م.ب`);
  function openForms() {
    stopRun(false); leaveWelcome();
    userMsg("النماذج");
    departmentsMessage("اختر الإدارة لترى نماذجها:", state.forms);
  }
  function departmentsMessage(text, deps) {
    const v = botMsg(); v.stack.classList.add("full");
    v.bubble.append(el("p", "lead-text", text));
    v.bubble.append(departmentList(deps));
    v.stack.append(el("div", "stamp", clock()));
    announce(text); scrollEnd();
  }
  function departmentList(deps) {
    const card = el("div", "qcard");
    card.append(el("h2", "qhead", "الإدارات"));
    if (!deps.length) card.append(el("div", "empty-q", "لا توجد نماذج بعد."));
    deps.forEach(d => {
      const b = el("button", "qrow"); b.type = "button";
      const ic = el("span", "tile-ic"); ic.append(svg("form"));
      const t = el("span", "qtext"); t.append(el("b", null, d.name), el("small", null, d.forms === 1 ? "نموذج واحد" : d.forms === 2 ? "نموذجان" : `${fmt(d.forms)} ${d.forms <= 10 ? "نماذج" : "نموذجاً"}`));
      const go = svg("go"); go.classList.add("go");
      b.append(ic, t, go); b.onclick = () => openDepartment(d); card.append(b);
    });
    return card;
  }
  async function openDepartment(d) {
    stopRun(false); leaveWelcome();
    userMsg(`نماذج ${d.name}`);
    const v = botMsg(); v.stack.classList.add("full");
    try {
      const r = await (await api(`/api/forms/department/${d.id}`)).json();
      v.bubble.append(el("p", "lead-text", `نماذج ${r.department.name}:`), formList(r.forms, true));
    } catch (e) { v.bubble.append(el("p", "lead-text", e.message)); }
    v.stack.append(el("div", "stamp", clock()));
    const back = el("button", "plain", "إدارة أخرى"); back.type = "button"; back.onclick = openForms;
    const box = el("div", "quick"); box.append(back); v.stack.append(box);
    scrollEnd();
  }
  function formList(forms, inDepartment) {
    const list = el("div", "forms");
    if (!forms.length) list.append(el("div", "empty-q", "لا توجد نماذج متاحة هنا الآن."));
    forms.forEach(f => {
      const row = el("div", "form-row");
      const ic = el("span", "tile-ic"); ic.append(svg("form"));
      const t = el("span", "form-t");
      t.append(el("b", null, f.title));
      if (f.description) t.append(el("small", null, f.description));
      const updated = new Date(f.updated * 1000).toLocaleDateString("ar-SA-u-nu-latn-ca-gregory", { year: "numeric", month: "numeric", day: "numeric" });
      const meta = el("span", "form-meta");
      [f.kind, kb(f.size), inDepartment ? null : f.department, `حُدّث ${updated}`].filter(Boolean).forEach(x => meta.append(el("bdi", null, x)));
      t.append(meta);
      const a = el("a", "btn-dl"); a.href = f.url; a.append(svg("download"), el("span", null, "تنزيل"));
      a.setAttribute("aria-label", `تنزيل ${f.title}`);
      row.append(ic, t, a); list.append(row);
    });
    return list;
  }

  // ---------- calculators: a form in the conversation, a result with the articles it rests on ----------
  function leaveWelcome() {
    if (state.welcome) { state.welcome.remove(); state.welcome = null; $("log-inner").classList.remove("fresh"); }
  }
  const toLatin = t => String(t || "").replace(/[٠-٩]/g, d => "٠١٢٣٤٥٦٧٨٩".indexOf(d)).replace(/[۰-۹]/g, d => "۰۱۲۳۴۵۶۷۸۹".indexOf(d)).trim();
  const SHORT = { years: "سنوات الاستحقاق", used: "أيام التمتع", salary: "الراتب", months: "الأشهر", age: "العمر", since: "تاريخ الرتبة", birth: "تاريخ الميلاد" };

  function openCalc(key) {
    const c = state.calcs.find(x => x.key === key);
    if (!c) return;
    stopRun(false); leaveWelcome();
    userMsg(`حاسبة ${c.title}`);
    const v = botMsg(), uid = `calc-${Date.now().toString(36)}`;
    v.bubble.classList.add("calc"); v.stack.classList.add("full");
    v.bubble.append(el("p", "lead-text", "لا أطّلع على بياناتك المسجلة لدى جهتك، لكن أحسبها معك من نص النظام."));
    const form = el("form", "calc-form"); form.noValidate = true; form.setAttribute("aria-label", c.title);
    const head = el("div", "calc-head"); head.append(svg(c.icon in ICON ? c.icon : "calc"), el("b", null, c.title));
    form.append(head);
    const values = {}, rows = [];
    const fromPortal = c.fields.some(f => f.name === "category") && ["officer", "individual", "civilian"].includes(state.me.category);
    if (fromPortal) values.category = state.me.category;
    const visible = f => !f.show_if || Object.entries(f.show_if).every(([k, ok]) => ok.includes(values[k]));
    let rankSel = null;
    const fillRanks = () => {
      if (!rankSel) return;
      const list = (c.ranks || {})[values.category] || [];
      rankSel.textContent = "";
      const first = el("option", null, list.length ? "اختر الرتبة" : "اختر الصفة أولاً"); first.value = ""; rankSel.append(first);
      list.forEach(r => { const o = el("option", null, r); o.value = r; if (r === values.rank) o.selected = true; rankSel.append(o); });
      if (!list.includes(values.rank)) values.rank = "";
      rankSel.disabled = !list.length;
    };
    const refresh = () => rows.forEach(([f, row]) => { row.hidden = !visible(f); });
    c.fields.forEach((f, i) => {
      const id = `${uid}-${i}`;
      let row;
      if (f.type === "choice") {
        row = el("fieldset", "calc-row"); const lg = el("legend", null, f.label);
        if (f.name === "category" && fromPortal) lg.append(el("span", "from", "من بوابة موارد"));
        row.append(lg);
        const seg = el("div", "seg");
        if (f.options.length === 1 && values[f.name] == null) values[f.name] = f.options[0].value;   // the only open path
        f.options.forEach(o => {
          const lab = el("label"), r = el("input"); r.type = "radio"; r.name = id; r.value = o.value;
          if (values[f.name] === o.value || (values[f.name] == null && f.name === "pilot" && o.value === "no")) { r.checked = true; values[f.name] = o.value; }
          r.onchange = () => { values[f.name] = o.value; if (f.name === "category") fillRanks(); refresh(); };
          lab.append(r, el("span", null, o.label)); seg.append(lab);
        });
        row.append(seg);
      } else {
        row = el("div", f.type === "number" ? "calc-row half" : "calc-row");
        const lab = el("label", null, f.label); lab.htmlFor = id; row.append(lab);
        let input;
        if (f.type === "rank" || f.type === "select") {
          input = el("select"); input.onchange = () => { values[f.name] = input.value; };
          if (f.type === "rank") rankSel = input;
          else {
            const first = el("option", null, "اختر"); first.value = ""; input.append(first);
            f.options.forEach(o => { const op = el("option", null, o.label); op.value = o.value; input.append(op); });
          }
        } else {
          input = el("input"); input.type = "text"; input.autocomplete = "off";
          input.inputMode = f.type === "hijri" ? "numeric" : "decimal";
          if (f.type === "hijri") { input.placeholder = "1442/05/10"; input.dir = "ltr"; }
          input.oninput = () => { values[f.name] = input.value; };
        }
        input.id = id; input.name = f.name; row.append(input);
        if (f.type === "hijri") { const h = el("span", "hint", "السنة/الشهر/اليوم"); h.id = `${id}-h`; input.setAttribute("aria-describedby", h.id); row.append(h); }
      }
      rows.push([f, row]); form.append(row);
    });
    fillRanks(); refresh();
    const err = el("p", "calc-err"); err.setAttribute("role", "alert");
    const go = el("button", "btn", "احسب"); go.type = "submit";
    const actions = el("div", "calc-actions"); actions.append(go, err);
    form.append(actions);
    // once calculated, the form folds into one line of what was entered, with a way back to it
    const sum = el("div", "calc-sum"), sumText = el("span"), edit = el("button", null, "تعديل");
    edit.type = "button"; sum.append(svg(c.icon in ICON ? c.icon : "calc"), sumText, edit);
    form.append(sum);
    edit.onclick = () => { form.classList.remove("done"); const f = form.querySelector("input:not([type=radio]), select"); if (f) f.focus(); };
    const summary = () => {
      const parts = [];
      c.fields.forEach(f => {
        if (!visible(f)) return;
        const val = toLatin(values[f.name]); if (!val) return;
        if (f.type === "choice" || f.type === "select") {
          if (f.name === "pilot") { if (val === "yes") parts.push("طيار"); return; }
          const o = (f.options || []).find(x => x.value === values[f.name]); if (o) parts.push(o.label); return;
        }
        parts.push(f.type === "rank" ? val : `${SHORT[f.name] || f.label} ${val}`);
      });
      return parts.join("، ");
    };
    let shown = null;
    form.addEventListener("submit", async e => {
      e.preventDefault(); err.textContent = "";
      const inputs = {};
      for (const [f] of rows) {
        if (!visible(f)) continue;
        const val = toLatin(values[f.name]);
        if (!val) { if (f.optional) continue; err.textContent = `أكمل: ${f.label}`; return; }
        inputs[f.name] = val;
      }
      go.disabled = true;
      try {
        const r = await (await api("/api/calculate", { key, inputs })).json();
        if (shown) shown.m.remove();
        shown = calcResult(r);
        sumText.textContent = summary(); form.classList.add("done");
      } catch (x) { err.textContent = x.message; }
      finally { go.disabled = false; }
    });
    v.bubble.append(form); scrollEnd();
    const firstInput = form.querySelector("input:not([type=radio]), select, input[type=radio]");
    if (firstInput && !EMBED) firstInput.focus({ preventScroll: true });
  }

  // the result: what it comes to in large type, how it was worked out, the articles it rests on
  function calcResult(r) {
    const v = botMsg(), b = v.bubble;
    b.classList.add("result"); v.stack.classList.add("full");
    const cut = r.answer.indexOf(":");
    const label = cut > 0 ? r.answer.slice(0, cut).trim() : r.title, value = cut > 0 ? r.answer.slice(cut + 1).trim() : r.answer;
    const big = el("p", "res-value"), num = /^([\d.,٬]+)\s+(.+)$/.exec(value);   // "40 يوماً": the number large, its unit beside it
    if (num) big.append(num[1], " ", el("small", null, num[2])); else big.textContent = value;
    if (!num && value.length > 14) big.classList.add("long");
    b.append(el("p", "res-label", label), big);
    const lines = [...(r.details || []), ...(r.conditions || [])];
    if (lines.length) { const ul = el("ul", "calc-details"); lines.forEach(d => ul.append(el("li", null, d))); b.append(ul); }
    const srcs = el("div", "calc-srcs");
    (r.sources || []).forEach(s => {
      const name = `المادة ${fmt(s.article)} من ${s.system}`;
      if (!s.text) { const tag = el("span", "src static"); tag.append(svg("doc"), el("span", null, name)); srcs.append(tag); return; }
      const open = el("button", "src"); open.type = "button"; open.setAttribute("aria-haspopup", "dialog");
      open.append(svg("doc"), el("span", null, name));
      open.onclick = () => openSheet({ title: `المادة ${fmt(s.article)}`, system: s.system, text: s.text, approved: !!s.official,
        stored: !s.official, article: s.article }, open);
      srcs.append(open);
    });
    b.append(srcs);
    v.stack.append(el("div", "stamp", `${clock()}، ${r.disclaimer || "تقدير من نص النظام، والرصيد الرسمي لدى جهتك."}`));
    announce(r.answer); scrollEnd();
    return v;
  }

  // a question a calculator answers better: offer it under the answer
  const CALC_INTENTS = [
    ["promotion", /(متي|موعد|باقي|كم\s*(سنه|سنة)|اترقي|اترقى|يترقي).{0,30}ترق|ترقيتي|اترق[يى]/],
    ["retirement_age", /(سن|عمر)\s*(ال)?تقاعد|متي\s*(ا|ي)تقاعد|اتقاعد\s*متي/],
    ["pension", /معاش|مكاف(ا|ء)?(ه|ة)\s*(نهايه|نهاية)|راتب\s*(ال)?تقاعد/],
    ["leave", /رصيد.{0,12}اجاز|باقي.{0,15}اجاز|تعويض.{0,12}اجاز/],
    ["service", /مد(ة|ه)\s*(ال)?خدم|كم\s*(سنوات|مد(ة|ه))\s*خدمت|خدمتي\s*كم/],
  ];
  function calcOffer(stack, question) {
    const t = (question || "").replace(/[ً-ْـ]/g, "").replace(/[إأآ]/g, "ا").replace(/ى/g, "ي");
    const hit = CALC_INTENTS.find(([k, re]) => re.test(t) && state.calcs.some(c => c.key === k));
    if (!hit) return;
    const c = state.calcs.find(x => x.key === hit[0]);
    const b = el("button", "calc-chip"); b.type = "button"; b.append(svg(c.icon in ICON ? c.icon : "doc"), el("span", null, `احسبها لي: ${c.title}`));
    b.onclick = () => openCalc(c.key);
    const box = el("div", "quick"); box.append(b); stack.append(box);
  }

  // ---------- asking: streamed over fetch, stoppable ----------
  function setBusy(on) {
    setStatus(on ? "busy" : "idle");
    const b = $("send-btn"); b.textContent = "";
    if (on) { b.classList.add("stop"); b.append(el("i"), el("span", null, "إيقاف")); b.setAttribute("aria-label", "إيقاف البحث"); }
    else { b.classList.remove("stop"); b.append(svg("send")); b.setAttribute("aria-label", "إرسال"); }
  }

  async function ask(question, { entryId = null, forceSystem = null } = {}) {
    question = question.trim();
    if (!question) return;
    stopRun(false);                                   // a new question replaces one still being answered
    leaveWelcome();
    userMsg(question);
    const run = { ctrl: new AbortController(), view: waiting(), meta: null, text: "", done: false, question, entryId };
    state.run = run; setBusy(true);
    const ctx = forceSystem != null ? forceSystem : state.ctx;
    try {
      const res = await api("/api/chat", { question, conversation_id: state.conv, context_system: ctx, entry_id: entryId }, run.ctrl.signal);
      const reader = res.body.getReader(), dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let cut;
        while ((cut = buf.indexOf("\n\n")) >= 0) {
          const raw = buf.slice(0, cut); buf = buf.slice(cut + 2);
          const ev = /^event: (\w+)/m.exec(raw), da = /^data: (.*)$/m.exec(raw);
          if (ev && da) handle(run, ev[1], JSON.parse(da[1]));
        }
      }
      if (!run.done) cutShort(run);
    } catch (err) {
      if (err.name === "AbortError") return;           // stopped: stopRun() already showed it
      if (run.meta) { cutShort(run); return; }
      clearWait(run);
      const expired = state.me.public ? "انتهت الجلسة، سأفتح محادثة جديدة." : "انتهت جلستك، سجّل الدخول من جديد.";
      run.view.bubble.textContent = ""; run.view.bubble.append(el("p", "lead-text", err.status === 401 ? expired : err.message));
      if (err.status === 401) setTimeout(() => location.reload(), 1500);
    } finally {
      if (state.run === run) { state.run = null; setBusy(false); }
      scrollEnd();
    }
  }

  // the waiting bubble: stages, elapsed seconds, and the stored text on request after a long wait
  function waiting() {
    const v = botMsg();
    const list = el("ol", "stages"); list.setAttribute("aria-label", "ما يفعله فطين الآن");
    const step = text => { const li = el("li"); li.append(el("span", "dot"), el("span", null, text)); return li; };
    v.s = [step("أبحث في الأنظمة…"), step("أصيغ الإجابة")];
    list.append(...v.s);
    v.foot = el("div", "wait-foot"); v.secs = el("span"); v.foot.append(v.secs); v.foot.hidden = true;
    v.bubble.append(list, v.foot);
    v.list = list;
    stage(v, 0);
    v.started = Date.now();
    v.timer = setInterval(() => tick(v), 1000);
    announce("فطين يبحث عن إجابتك");
    return v;
  }
  function stage(v, n, text) {
    v.s.forEach((li, i) => {
      li.className = i < n ? "done" : i === n ? "now" : "";
      const d = li.querySelector(".dot"); d.textContent = ""; if (i < n) d.append(svg("check"));
    });
    if (text) v.s[n].lastChild.textContent = text;
  }
  function tick(v) {
    const s = Math.round((Date.now() - v.started) / 1000);
    if (!v.foot) return;
    if (s >= 5) { v.foot.hidden = false; v.secs.textContent = `مضى ${fmt(s)} ثانية`; }
    const run = state.run;
    if (s >= 45 && !v.nowBtn && run && run.view === v && run.meta && run.meta.fallback) {
      v.nowBtn = el("button", "now-btn", "اعرض نص المادة الآن"); v.nowBtn.type = "button";
      v.nowBtn.onclick = () => stopRun(false); v.foot.append(v.nowBtn);
    }
  }
  function clearWait(run) {
    const v = run.view; clearInterval(v.timer);
    if (v.list) { v.list.remove(); v.list = null; } if (v.foot) { v.foot.remove(); v.foot = null; }
  }

  function handle(run, type, d) {
    const v = run.view;
    if (type === "meta") {
      run.meta = d; state.conv = d.conversation_id;
      if (d.kind === "answer") {
        if (d.phrasing) {
          const found = d.source.article ? `وجدت ${d.source.unit || "المادة"} ${fmt(d.source.article)} من ${d.source.system}` : `وجدت الإجابة في ${d.source.system}`;
          v.s[0].lastChild.textContent = found;
          stage(v, 1, d.source.article_text ? "أصيغ الإجابة من نص المادة…" : "أصيغ الإجابة من نص المصدر…"); announce(found);
        } else { clearWait(run); buildAnswer(run); }
        return;
      }
      clearWait(run); run.done = true;
      buildOther(run, d);
      return;
    }
    if (type === "status") { if (v.list && v.s[0].className === "now") v.s[0].lastChild.textContent = d.text; announce(d.text); return; }
    if (type === "token") {
      if (!v.ans) { clearWait(run); buildAnswer(run); }
      v.ans.textContent += d.t; run.text += d.t; scrollEnd(); return;
    }
    if (type === "replace") {
      if (!v.ans) { clearWait(run); buildAnswer(run); }
      v.ans.textContent = d.text; run.text = d.text; run.replaced = true;
      if (d.note) v.notes.append(el("div", "note", d.note));
      return;
    }
    if (type === "done") {
      run.done = true;
      if (v.ans) { v.ans.classList.remove("streaming"); finishAnswer(run); announce(v.ans.textContent); }
      tell("answer");
    }
  }

  // an answer: the ruling, what it answered, its source on request, notes, and the next steps
  function buildAnswer(run) {
    const d = run.meta, v = run.view;
    v.bubble.textContent = "";
    if (d.greeting) v.bubble.append(el("p", "greet", d.greeting));
    if (d.elsewhere) v.bubble.append(el("div", "note info", `لم أجد هذا في ${d.elsewhere}، ووجدته في ${d.source.system}:`));
    v.ans = el("p", "answer streaming"); v.bubble.append(v.ans);
    const norm = t => (t || "").replace(/[ً-ْـ]/g, "").replace(/[إأآ]/g, "ا").replace(/ة/g, "ه").replace(/ى/g, "ي").replace(/[^؀-ۿ0-9a-z ]/gi, " ").replace(/\s+/g, " ").trim();
    if (d.matched && norm(d.matched) !== norm(run.question)) { const m = el("p", "matched"); m.append("أجبت عن: ", el("q", null, d.matched)); v.bubble.append(m); }
    if (d.source && d.source.text) {
      const src = d.source, approved = !!src.official;
      const card = el("button", "srccard"); card.type = "button"; card.setAttribute("aria-haspopup", "dialog");
      const ic = el("span", "tile-ic"); ic.append(svg("doc"));
      const t = el("span", "src-t");
      t.append(el("b", null, src.article ? `${src.unit || "المادة"} ${fmt(src.article)}` : src.system), el("small", null, src.article ? src.system : "نص المصدر"));
      card.append(ic, t);
      if (approved) { const ok = el("span", "src-ok"); ok.append(svg("check"), el("span", null, "نص معتمد")); card.append(ok); }
      const open = el("span", "src-open"); open.append(el("span", null, "النص"), svg("go")); card.append(open);
      card.setAttribute("aria-label", src.article ? `نص المادة ${src.article} من ${src.system}` : `نص المصدر من ${src.system}`);
      card.onclick = () => openSheet({ title: src.article ? `${src.unit || "المادة"} ${fmt(src.article)}` : "نص المصدر", system: src.system, text: src.text, approved,
        stored: !!src.article_text && !approved, article: src.article, answer: d.phrasing && !run.replaced ? run.text : "" }, card);
      v.bubble.append(card);
    }
    v.notes = el("div", "notes");
    (d.notes || []).forEach(n => v.notes.append(el("div", "note", n)));
    (d.hints || []).forEach(n => v.notes.append(el("div", "note info", n)));
    v.bubble.append(v.notes);
    scrollEnd();
  }

  function finishAnswer(run) {
    const d = run.meta, v = run.view;
    if (v.finished) return; v.finished = true;
    const stamp = el("div", "stamp"); stamp.append(el("span", null, clock()), tools(run));
    v.stack.append(stamp);
    calcOffer(v.stack, run.question);
    if (d.related && d.related.length) v.stack.append(quick(d.related.slice(0, 3), q => ask(q.question, { entryId: q.id })));
    state.answers++;
    if (state.answers === 3 && !state.askedXp) setTimeout(askExperience, 900);
    scrollEnd();
  }

  function tools(run) {
    const mid = run.meta.message_id, box = el("span", "tools");
    const up = el("button", "up"), down = el("button", "down"), copy = el("button");
    [[up, "up", "مفيدة"], [down, "down", "غير مفيدة"], [copy, "copy", "نسخ الإجابة"]].forEach(([b, ic, label]) => {
      b.type = "button"; b.append(svg(ic)); b.setAttribute("aria-label", label); b.title = label;
    });
    [up, down].forEach(b => b.setAttribute("aria-pressed", "false"));
    let reasons = null;
    const send = async (value, reason) => {
      try { await api("/api/rate", { message_id: mid, value, reason }); if (value === "up") announce("شكراً لك"); }
      catch (e) { run.view.notes.append(el("div", "note", e.message)); }
    };
    up.onclick = () => { up.setAttribute("aria-pressed", "true"); down.setAttribute("aria-pressed", "false"); if (reasons) reasons.hidden = true; send("up"); };
    down.onclick = () => {
      down.setAttribute("aria-pressed", "true"); up.setAttribute("aria-pressed", "false"); send("down");
      if (!reasons) {
        reasons = el("div", "reasons"); reasons.append(el("span", null, "ما المشكلة؟"));
        const thanks = el("span", null, ""); thanks.setAttribute("role", "status");
        state.reasons.forEach(rs => {
          const c = el("button", null, rs); c.type = "button"; c.setAttribute("aria-pressed", "false");
          c.onclick = () => { reasons.querySelectorAll("button").forEach(y => y.setAttribute("aria-pressed", String(y === c))); send("down", rs); thanks.textContent = "وصلت ملاحظتك."; };
          reasons.append(c);
        });
        reasons.append(thanks);
        run.view.stack.append(reasons); scrollEnd();
      }
      reasons.hidden = false;
    };
    copy.onclick = async () => {
      const d = run.meta, cite = d.source.system + (d.source.article ? `، ${d.source.unit || "المادة"} ${d.source.article}` : "");
      try { await navigator.clipboard.writeText(`${run.view.ans.textContent}\n(${cite})`); copy.title = "نُسخت"; announce("نُسخت الإجابة"); }
      catch (e) { const range = document.createRange(); range.selectNodeContents(run.view.ans); const sel = getSelection(); sel.removeAllRanges(); sel.addRange(range); announce("حدّدت الإجابة، انسخها"); }
    };
    box.append(up, down, copy);
    return box;
  }

  // a clarification, "not found", or a fixed reply (greeting, privacy, emergency)
  function buildOther(run, d) {
    const v = run.view; v.bubble.textContent = "";
    if (d.kind === "chat" && d.urgent) {
      v.bubble.classList.add("urgent"); v.bubble.setAttribute("role", "alert");
      v.bubble.append(el("div", "urgent-title", d.intent === "distress" ? "لست وحدك" : "تنبيه عاجل"));
    }
    v.bubble.append(el("p", "lead-text", d.text));
    v.stack.append(el("div", "stamp", clock()));
    if (d.kind === "forms") {
      v.stack.classList.add("full");
      if ((d.forms || []).length) v.bubble.append(formList(d.forms));
      if ((d.departments || []).length) v.bubble.append(departmentList(d.departments));
      if ((d.forms || []).length && state.forms.length) { const b = el("button", "plain", "كل النماذج"); b.type = "button"; b.onclick = openForms; const box = el("div", "quick"); box.append(b); v.stack.append(box); }
    } else if (d.kind === "clarify_system") {
      const box = el("div", "quick");
      d.systems.forEach(s => { const b = el("button", null, s.name); b.type = "button"; b.onclick = () => ask(run.question, { forceSystem: s.index }); box.append(b); });
      v.stack.append(box);
    } else if (d.kind === "not_found") {
      v.bubble.append(el("p", "sub", "جرّب ذكر النظام أو رقم المادة، أو صياغة أقصر."));
      if ((d.options || []).length) { v.stack.append(el("div", "sub", "ربما تقصد:")); v.stack.append(quick(d.options, q => ask(q.question, { entryId: q.id }))); }
    } else if ((d.options || []).length) {
      if (d.kind === "chat") v.stack.append(el("div", "sub", "إجراءات قد تخص حالتك:"));
      v.stack.append(quick(d.options, q => ask(q.question, { entryId: q.id })));
    }
    if (d.kind !== "chat" && d.kind !== "forms") calcOffer(v.stack, run.question);
    if (d.kind === "chat" && (d.intent === "greeting" || d.intent === "identity")) {
      const b = el("button", "plain", "اعرض المواضيع"); b.type = "button"; b.onclick = topicsMessage;
      const box = el("div", "quick"); box.append(b); v.stack.append(box);
    }
    announce(d.text);
    tell("answer");
    scrollEnd();
  }

  // stopping: what was written stays; otherwise the stored text the answer comes from
  function stopRun(silent) {
    const run = state.run;
    if (!run) return;
    state.run = null; setBusy(false);
    run.ctrl.abort();
    clearWait(run);
    if (silent) { run.view.m.remove(); return; }
    const v = run.view;
    if (!v.ans && run.meta && run.meta.kind === "answer") { buildAnswer(run); v.ans.textContent = run.meta.fallback || ""; }
    if (v.ans) {
      v.ans.classList.remove("streaming");
      const s = el("span", "stopped"); s.append(el("i"), document.createTextNode(run.text ? "أوقفت الإجابة" : "أوقفت الصياغة، وهذا النص كما ورد في البيانات"));
      v.notes.append(s);
      finishAnswer(run);
      if (run.text && run.meta.source && run.meta.source.id) {
        const more = el("button", "plain", "أكمل الإجابة"); more.type = "button";
        more.onclick = () => ask(run.question, { entryId: run.meta.source.id });
        const box = el("div", "quick"); box.append(more); v.stack.insertBefore(box, v.stack.querySelector(".quick"));
      }
    } else {
      v.bubble.textContent = ""; const s = el("span", "stopped"); s.append(el("i"), document.createTextNode("أوقفت البحث.")); v.bubble.append(s);
    }
    announce("أوقفت الإجابة");
    scrollEnd();
  }

  // the stream ended without "done" (network cut, server restart): say so instead of a blinking cursor
  function cutShort(run) {
    clearWait(run);
    if (!run.view.ans) return;
    run.view.ans.classList.remove("streaming");
    run.view.notes.append(el("div", "note", "انقطع الاتصال قبل اكتمال الإجابة. أعد إرسال السؤال للحصول عليها كاملة."));
    finishAnswer(run);
  }
  function announce(text) { const s = $("sr-live"); s.textContent = ""; setTimeout(() => { s.textContent = text; }, 50); }

  function askExperience() {
    if (!state.conv || state.run) return;
    state.askedXp = true;
    const { bubble } = botMsg();
    bubble.append(el("p", "lead-text", "سؤال سريع: كيف تقيّم تجربتك مع فطين حتى الآن؟"));
    const stars = el("div", "stars"); stars.setAttribute("role", "group"); stars.setAttribute("aria-label", "التقييم من ١ إلى ٥");
    const sub = el("p", "sub", "١ ضعيفة، ٥ ممتازة");
    const conv = state.conv;
    for (let n = 1; n <= 5; n++) {
      const s = el("button", null, fmt(n)); s.type = "button"; s.setAttribute("aria-pressed", "false");
      s.onclick = async () => {
        stars.querySelectorAll("button").forEach(y => y.setAttribute("aria-pressed", String(y === s)));
        try { await api("/api/rate-session", { conversation_id: conv, score: n }); sub.textContent = "شكراً، وصل تقييمك."; } catch (e) { sub.textContent = e.message; }
      };
      stars.append(s);
    }
    bubble.append(stars, sub); scrollEnd();
  }

  // ---------- composer ----------
  const q = $("q");
  const grow = () => { q.style.height = "auto"; const h = Math.max(38, Math.min(q.scrollHeight, 160)); q.style.height = h + "px"; q.classList.toggle("tall", q.scrollHeight > 160); };
  const count = () => { const n = q.value.length, c = $("count"); c.textContent = n > 700 ? `${fmt(n)} / ${fmt(1000)}` : ""; c.classList.toggle("near", n > 900); };
  q.addEventListener("input", () => { grow(); count(); });
  $("send").addEventListener("submit", e => {
    e.preventDefault();
    if (state.run && !q.value.trim()) { stopRun(false); q.focus(); return; }   // the button is "stop" while busy
    const v = q.value; if (!v.trim()) return; q.value = ""; grow(); count(); ask(v);
  });
  $("send-btn").addEventListener("click", e => { if (state.run) { e.preventDefault(); stopRun(false); q.focus(); } });
  q.addEventListener("keydown", e => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("send").requestSubmit(); }
    else if (e.key === "Escape" && closeSheet()) { e.preventDefault(); }
    else if (e.key === "Escape" && state.run) { e.preventDefault(); stopRun(false); }
    else if (e.key === "Escape" && EMBED) { e.preventDefault(); tell("minimize"); }
  });
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape" || document.activeElement === q) return;
    if (closeSheet()) { e.preventDefault(); return; }
    if (state.run) stopRun(false);
    else if (EMBED && $("ctx-list").hidden) tell("minimize");      // Esc stops first; once idle it tucks the window away
  });
  window.addEventListener("message", e => { if (e.data && e.data.source === "fatin-host" && e.data.type === "focus") q.focus(); });

  // ---------- the source's text, over the conversation ----------
  const sheet = { opener: null, copy: "" };
  const plain = t => (t || "").replace(/[ً-ْـ]/g, "").replace(/[إأآ]/g, "ا").replace(/ة/g, "ه").replace(/ى/g, "ي")
    .replace(/[٠-٩]/g, d => "٠١٢٣٤٥٦٧٨٩".indexOf(d));
  const STOP = new Set(["في", "من", "علي", "الي", "عن", "او", "ان", "التي", "الذي", "هذا", "هذه", "ذلك", "مع", "لا", "ما", "كل", "بعد", "قبل",
    "حتي", "كان", "تكون", "يكون", "له", "لها", "به", "بها", "اذا", "ثم", "قد", "وفق", "وفقا"]);
  const words = t => plain(t).replace(/[^\u0600-\u06FF0-9 ]/g, " ").split(/\s+/)
    .map(w => w.replace(/^(وال|بال|فال|كال|لل|ال|و|ب|ف|ل)(?=...)/, "")).filter(w => w.length > 1 && !STOP.has(w));
  // the parts of the source the phrased answer repeats; none or all of it means nothing to point at
  function highlight(box, text, answer) {
    const said = new Set(words(answer)), frag = document.createDocumentFragment();
    let marked = 0, total = 0;
    text.split(/([،,.؛;:\n])/).forEach(p => {
      if (!p) return;
      const ws = words(p);
      if (/^[،,.؛;:\n]$/.test(p) || ws.length < 3) { frag.append(p); return; }
      total++;
      if (ws.filter(w => said.has(w)).length / ws.length < 0.6) { frag.append(p); return; }
      const lead = p.match(/^\s*/)[0], trail = p.match(/\s*$/)[0];
      frag.append(lead, el("mark", null, p.trim()), trail); marked++;
    });
    if (!marked || (total > 2 && marked === total)) { box.textContent = text; return false; }
    box.append(frag); return true;
  }
  function openSheet(o, opener) {
    $("sheet-title").textContent = o.title; $("sheet-sys").textContent = o.system || ""; $("sheet-sub").textContent = o.sub || "";
    const tags = $("sheet-tags"); tags.textContent = "";
    if (o.approved) { const ok = el("span", "tag ok"); ok.append(svg("check"), el("span", null, "نص معتمد")); tags.append(ok, el("span", "tag", "طابق الملف الرسمي كلمة بكلمة")); }
    else if (o.stored) tags.append(el("span", "tag", "نص المادة كما ورد في بيانات فطين"), el("span", "tag", "لم يُطابَق بالنص الرسمي بعد"));
    else tags.append(el("span", "tag", "النص كما ورد في البيانات"));
    const box = $("sheet-text"); box.textContent = "";
    $("sheet-legend").hidden = !(o.answer ? highlight(box, o.text, o.answer) : (box.textContent = o.text, false));
    $("sheet-copy-label").textContent = o.article ? "نسخ النص مع رقمها" : "نسخ النص";
    sheet.copy = `${o.text}\n(${o.system || ""}${o.article ? `، المادة ${o.article}` : ""})`;
    sheet.opener = opener || null;
    $("sheet-scrim").hidden = false; $("sheet").hidden = false; $("sheet-text").scrollTop = 0;
    $("sheet-close").focus();
  }
  function closeSheet() {
    if ($("sheet").hidden) return false;
    $("sheet").hidden = true; $("sheet-scrim").hidden = true;
    if (sheet.opener && sheet.opener.isConnected) sheet.opener.focus(); else q.focus();
    return true;
  }
  $("sheet-close").onclick = closeSheet; $("sheet-back").onclick = closeSheet; $("sheet-scrim").onclick = closeSheet;
  $("sheet-copy").onclick = async () => {
    try { await navigator.clipboard.writeText(sheet.copy); $("sheet-copy-label").textContent = "نُسخ النص"; announce("نُسخ النص"); }
    catch (e) { const range = document.createRange(); range.selectNodeContents($("sheet-text")); const sel = getSelection(); sel.removeAllRanges(); sel.addRange(range); announce("حدّدت النص، انسخه"); }
  };
  $("sheet").addEventListener("keydown", e => {            // the dialog keeps the keyboard until it is closed
    if (e.key !== "Tab") return;
    const f = [...$("sheet").querySelectorAll("button:not([hidden])")];
    const i = f.indexOf(document.activeElement);
    if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); }
    else if (!e.shiftKey && i === f.length - 1) { e.preventDefault(); f[0].focus(); }
  });

  boot();
})();
