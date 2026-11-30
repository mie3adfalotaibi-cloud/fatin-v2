/* Fatin inside the portal: a button with Fatin's picture that opens the chat in a window over the page
 * (approved design: docs/design.md).
 *
 *   <script src="https://fatin.example.gov.sa/static/embed.js" defer></script>
 *
 * Options on the script tag: data-side="left|right" (default left, the far side in RTL),
 * data-label="…" (the button's spoken name), data-greet="off" (no greeting beside the button).
 * Script API: window.Fatin.open() / .minimize() / .close().
 * Minimise keeps the conversation; close ends it. While minimised, new replies show as a count on the button.
 * The window can be widened from its own header without losing the conversation.
 * Messages from the window are accepted only from Fatin's own origin and its own frame.
 */
(function () {
  "use strict";
  if (window.Fatin && window.Fatin.version) return;            // loaded twice
  var me = document.currentScript;
  if (!me || !me.src) return;
  var ORIGIN = new URL(me.src).origin;
  var side = me.getAttribute("data-side") === "right" ? "right" : "left";
  var other = side === "left" ? "right" : "left";
  var label = me.getAttribute("data-label") || "فطين، مساعد الأنظمة";
  var greet = me.getAttribute("data-greet") !== "off";
  var KEY = "fatin.embed.open", GREETED = "fatin.embed.greeted";
  var edge = "max(20px,env(safe-area-inset-" + side + ",0px))", foot = "max(20px,env(safe-area-inset-bottom,0px))";
  var FONT = "'IBM Plex Sans Arabic','Segoe UI',Tahoma,sans-serif";

  var css = [
    ":host{all:initial}",
    ".launch{position:fixed;" + side + ":" + edge + ";bottom:" + foot + ";z-index:2147483000;width:64px;height:64px;box-sizing:border-box;",
    "border-radius:50%;border:3px solid #1c8354;background:#dff6e6;padding:0;cursor:pointer;display:grid;place-items:center;",
    "box-shadow:0 8px 20px rgba(19,87,58,.30);transition:transform .15s ease}",
    ".launch:hover{transform:scale(1.05)}",
    ".launch:focus-visible{outline:3px solid #1c8354;outline-offset:3px}",
    ".launch img{width:100%;height:100%;border-radius:50%;display:block;object-fit:cover}",
    ".launch svg{display:none;width:26px;height:26px;fill:none;stroke:#fff;stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round}",
    ".open .launch{background:#1c8354;border-color:#fff}",
    ".open .launch img{display:none}.open .launch svg{display:block}",
    ".badge{position:absolute;top:-6px;" + other + ":-6px;min-width:22px;height:22px;padding:0 6px;box-sizing:border-box;border-radius:11px;",
    "background:#cdb259;color:#2f2709;font:700 12px/18px " + FONT + ";text-align:center;border:2px solid #fff}",
    ".panel{position:fixed;" + side + ":" + edge + ";bottom:calc(" + foot + " + 76px);z-index:2147483000;width:420px;height:720px;",
    "max-width:calc(100vw - 40px);max-height:calc(100vh - 116px);border-radius:20px;overflow:hidden;background:#fafafa;",
    "border:1px solid #dce4e0;box-shadow:0 28px 70px rgba(16,40,30,.28)}",
    ".panel.wide{width:760px;height:calc(100vh - 116px)}",
    ".panel iframe{width:100%;height:100%;border:0;display:block;background:#fafafa}",
    ".nudge{position:fixed;" + side + ":calc(" + edge + " + 80px);bottom:calc(" + foot + " + 14px);z-index:2147483000;width:330px;",
    "max-width:calc(100vw - 120px);box-sizing:border-box;direction:rtl;font-family:" + FONT + ";color:#1f2a24;background:#fff;",
    "border:1px solid #dce4e0;border-radius:18px;border-bottom-" + side + "-radius:4px;box-shadow:0 16px 40px rgba(16,40,30,.18);",
    "padding:12px 14px 14px;display:flex;flex-direction:column;gap:8px}",
    ".n-top{display:flex;align-items:center;gap:8px}",
    ".n-name{font-size:15px;font-weight:700;color:#13573a}",
    ".n-tag{font-size:11.5px;font-weight:600;color:#6b5617;background:#f6eed2;border:1px solid #e7d9a4;border-radius:99px;padding:1px 8px}",
    ".n-x{margin-inline-start:auto;width:36px;height:36px;border:0;border-radius:9px;background:#f3f5f4;color:#4e5a54;cursor:pointer;display:grid;place-items:center}",
    ".n-x svg{width:15px;height:15px;fill:none;stroke:currentColor;stroke-width:2.2;stroke-linecap:round}",
    ".nudge p{margin:0;font-size:14.5px;line-height:1.8}",
    ".n-go{align-self:flex-start;height:42px;padding:0 16px;border:0;border-radius:12px;background:#1c8354;color:#fff;font:600 14px " + FONT + ";cursor:pointer}",
    ".n-go:hover{background:#156b44}",
    ".n-x:focus-visible,.n-go:focus-visible{outline:3px solid #1c8354;outline-offset:2px}",
    "[hidden]{display:none!important}",
    "@media (max-width:480px){.panel,.panel.wide{inset:0;width:auto;height:auto;max-width:none;max-height:none;border-radius:0;border:0}",
    ".open .launch{display:none}}",
    "@media (prefers-reduced-motion:reduce){.launch{transition:none}}"
  ].join("");

  var host = document.createElement("div");
  host.setAttribute("data-fatin", "");
  var root = host.attachShadow ? host.attachShadow({ mode: "closed" }) : host;
  try {                                     // constructed sheets are not blocked by the portal's style-src policy
    var sheet = new CSSStyleSheet(); sheet.replaceSync(css); root.adoptedStyleSheets = [sheet];
  } catch (e) {
    var st = document.createElement("style"); st.textContent = css; root.appendChild(st);
  }
  var SVGNS = "http://www.w3.org/2000/svg";
  function icon(d) {
    var s = document.createElementNS(SVGNS, "svg"), p = document.createElementNS(SVGNS, "path");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true"); p.setAttribute("d", d); s.appendChild(p);
    return s;
  }
  function node(tag, cls, text) { var n = document.createElement(tag); if (cls) n.className = cls; if (text) n.textContent = text; return n; }

  var wrap = document.createElement("div");
  var btn = node("button", "launch");
  btn.type = "button";
  btn.setAttribute("aria-label", label); btn.setAttribute("aria-expanded", "false"); btn.setAttribute("aria-controls", "fatin-panel");
  var img = document.createElement("img"); img.src = ORIGIN + "/static/brand/fatin-192.png"; img.alt = "";
  var badge = node("span", "badge"); badge.hidden = true; badge.setAttribute("aria-hidden", "true");
  btn.appendChild(img); btn.appendChild(icon("M6 9l6 6 6-6")); btn.appendChild(badge);
  var panel = node("section", "panel");
  panel.id = "fatin-panel"; panel.hidden = true; panel.setAttribute("aria-label", "فطين");

  // the greeting beside the button: once a session, never over an open window, gone for good when dismissed
  var nudge = node("section", "nudge"); nudge.hidden = true; nudge.setAttribute("aria-label", "رسالة من فطين");
  var head = node("div", "n-top"), x = node("button", "n-x");
  x.type = "button"; x.setAttribute("aria-label", "إخفاء الرسالة"); x.appendChild(icon("M6 6l12 12M18 6L6 18"));
  head.appendChild(node("span", "n-name", "فطين")); head.appendChild(node("span", "n-tag", "مساعد آلي")); head.appendChild(x);
  var go = node("button", "n-go", "اسأل فطين"); go.type = "button";
  nudge.appendChild(head);
  nudge.appendChild(node("p", null, "السلام عليكم. عندك سؤال عن الإجازات أو الترقيات أو الجزاءات؟ اسألني وأجيبك بالمادة ونصها."));
  nudge.appendChild(go);

  wrap.appendChild(panel); wrap.appendChild(nudge); wrap.appendChild(btn); root.appendChild(wrap);

  var frame = null, unread = 0, nudgeCount = 0;
  var digits = new Intl.NumberFormat("ar-SA-u-nu-latn");
  function remember(k, v) { try { sessionStorage.setItem(k, v ? "1" : ""); } catch (e) { /* storage blocked */ } }
  function recall(k) { try { return sessionStorage.getItem(k) === "1"; } catch (e) { return k === GREETED; } }  // blocked: never nag
  function setUnread(n) {
    unread = n; badge.hidden = n === 0; badge.textContent = n > 9 ? "+" + digits.format(9) : digits.format(n);
    if (panel.hidden) btn.setAttribute("aria-label", n ? label + "، " + digits.format(n) + " رسالة جديدة" : label);
  }
  function post(type) { if (frame && frame.contentWindow) frame.contentWindow.postMessage({ source: "fatin-host", type: type }, ORIGIN); }

  function showNudge() {
    if (!greet || recall(GREETED) || !panel.hidden) return;
    nudge.hidden = false; nudgeCount = 1; setUnread(unread + 1);
  }
  function hideNudge() {
    if (nudge.hidden) return;
    nudge.hidden = true; remember(GREETED, true);
    if (nudgeCount) { nudgeCount = 0; setUnread(Math.max(unread - 1, 0)); }
  }

  function open() {
    hideNudge();
    if (!frame) {
      frame = document.createElement("iframe");
      frame.title = "محادثة فطين";
      frame.src = ORIGIN + "/?embed=1";
      frame.setAttribute("allow", "clipboard-write");
      frame.addEventListener("load", function () { post("focus"); });
      panel.appendChild(frame);
    }
    panel.hidden = false; wrap.className = "open";
    btn.setAttribute("aria-expanded", "true"); btn.setAttribute("aria-label", "تصغير فطين");
    setUnread(0); remember(KEY, true);
    post("focus");
  }
  function minimize() {
    if (panel.hidden) return;
    panel.hidden = true; wrap.className = "";
    btn.setAttribute("aria-expanded", "false"); setUnread(unread);
    remember(KEY, false); btn.focus();
  }
  function close() {                        // ends the conversation: the next open starts a new one
    minimize();
    if (frame) { frame.remove(); frame = null; }
    panel.classList.remove("wide");
    setUnread(0);
  }

  btn.addEventListener("click", function () { panel.hidden ? open() : minimize(); });
  go.addEventListener("click", open);
  x.addEventListener("click", function () { hideNudge(); btn.focus(); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !panel.hidden) minimize(); });
  window.addEventListener("message", function (e) {
    if (e.origin !== ORIGIN || !frame || e.source !== frame.contentWindow) return;
    var d = e.data || {};
    if (d.source !== "fatin") return;
    if (d.type === "minimize") minimize();
    else if (d.type === "close") close();
    else if (d.type === "wide") panel.classList.toggle("wide", !!d.on);
    else if (d.type === "answer" && panel.hidden) setUnread(unread + 1);
  });

  function mount() {
    document.body.appendChild(host);
    if (recall(KEY)) open();
    else if (greet) setTimeout(showNudge, 1500);
  }
  if (document.body) mount(); else document.addEventListener("DOMContentLoaded", mount);
  window.Fatin = { version: 7, open: open, minimize: minimize, close: close };
})();
