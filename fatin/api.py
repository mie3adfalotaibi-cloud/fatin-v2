"""HTTP API and static web UI. Run: python -m fatin serve (several workers: FATIN_WORKERS)."""
import logging

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import calculators
from .admin_api import make_router
from .forms import make_forms_router
from .auth import AuthError, HeaderAuth, make_auth
from .config import ROOT, Settings
from .service import Engine, chat_async
from .storage import rank
from .storage import REASONS

log = logging.getLogger("fatin.api")
COOKIE_PLAIN, COOKIE_HOST = "fatin_session", "__Host-fatin_session"   # __Host-: HTTPS only, no domain, path /
WEB = ROOT / "web"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
MAX_FAILED_LOGINS = 10


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ChatIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    conversation_id: int | None = None
    context_system: int | None = None
    entry_id: str | None = Field(default=None, max_length=16)


class CalcIn(BaseModel):
    key: str = Field(max_length=32)
    inputs: dict = Field(default_factory=dict)


class RateIn(BaseModel):
    message_id: int
    value: str
    reason: str | None = None


class SessionRateIn(BaseModel):
    conversation_id: int
    score: int
    comment: str | None = Field(default=None, max_length=500)


def create_app(cfg: Settings, engine: Engine | None = None, auth=None) -> FastAPI:
    engine = engine or Engine.build(cfg)
    store = engine.store
    auth = auth or make_auth(cfg, store)
    engine.maybe_purge(every_seconds=0)          # at start, then once a day from the knowledge watcher
    from .evaluation import seed_cases
    seed_cases(store, ROOT / "eval" / "eval_set.jsonl")
    engine.start_watcher()

    app = FastAPI(title="Fatin", docs_url=None, redoc_url=None, openapi_url=None)
    COOKIE = COOKIE_HOST if cfg.secure_cookies else COOKIE_PLAIN
    idle = cfg.session_idle_minutes * 60
    samesite = cfg.cookie_samesite.lower() if cfg.cookie_samesite.lower() in ("strict", "lax", "none") else "strict"
    if samesite == "none" and not cfg.secure_cookies:
        raise RuntimeError("FATIN_COOKIE_SAMESITE=none requires FATIN_SECURE_COOKIES=1 (HTTPS)")
    ancestors = " ".join(o for o in cfg.frame_ancestors.split() if o.startswith("https://") or o == "'self'")
    csp = CSP.replace("frame-ancestors 'none'", f"frame-ancestors {ancestors}") if ancestors else CSP

    def set_session_cookie(response: Response, token: str, max_age: int):
        response.set_cookie(COOKIE, token, httponly=True, samesite=samesite, secure=cfg.secure_cookies,
                            max_age=max_age, path="/")

    def client_ip(request: Request) -> str | None:
        """The employee's address: the proxy's own X-Forwarded-For entry (rightmost) when the peer is a
        trusted proxy, else the peer. Never a value the browser could have written."""
        peer = request.client.host if request.client else None
        fwd = request.headers.get("x-forwarded-for")
        if peer and fwd and peer.lower() in cfg.trusted_proxies:
            return fwd.split(",")[-1].strip()[:64] or peer
        return peer

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # SameSite=Strict cookies + a custom header on every write block cross-site requests (CSRF)
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith("/api/") \
                and request.headers.get("x-fatin") != "1":
            return JSONResponse({"detail": "طلب غير مسموح"}, status_code=403)
        resp = await call_next(request)
        path = request.url.path
        staff_page = path.startswith("/admin") or path.startswith("/static/admin")
        # framing: the chat only, and only by the configured portal origins; the dashboard never
        resp.headers["Content-Security-Policy"] = CSP if staff_page else csp
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        if not ancestors or staff_page:
            resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
        resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        # the portal page loads embed.js and the button image from Fatin's origin
        embeddable = ancestors and (path == "/static/embed.js" or path.startswith("/static/brand/"))
        resp.headers["Cross-Origin-Resource-Policy"] = "cross-origin" if embeddable else "same-origin"
        if cfg.secure_cookies:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000"
        resp.headers.setdefault("Cache-Control", "no-store" if request.url.path.startswith("/api/") else "no-cache")
        return resp

    def resolve_user(request: Request):
        u = store.user_for(request.cookies.get(COOKIE), idle)
        if u is None and isinstance(auth, HeaderAuth):
            u = auth.user_from_request(request.client.host if request.client else None, request.headers)
        return u

    def current_user(request: Request):
        u = resolve_user(request)
        if u is None:
            raise HTTPException(401, "يلزم تسجيل الدخول")
        return u

    # ---------------------------------------------------------------- probes and metrics
    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/readyz")
    def readyz():
        ok = store.ping() and len(engine.state.kb.entries) > 0
        return JSONResponse({"ok": ok}, status_code=200 if ok else 503)

    @app.get("/metrics")
    def metrics(request: Request):
        host = request.client.host if request.client else ""
        if host not in ("127.0.0.1", "::1", "localhost") and host.lower() not in cfg.trusted_proxies:
            raise HTTPException(403)
        return PlainTextResponse(engine.metrics.render({"kb_entries": len(engine.state.kb.entries),
                                                        "kb_version": engine.state.kb.version}))

    # ---------------------------------------------------------------- session
    @app.post("/api/login")
    def login(body: LoginIn, request: Request, response: Response):
        ip, name = client_ip(request), body.username.strip().lower()[:64]
        if store.failed_logins(name) >= MAX_FAILED_LOGINS:
            store.audit(None, "login.throttled", {"by": "account"}, subject=name, ip=ip)
            raise HTTPException(429, "محاولات دخول كثيرة لهذا الحساب، حاول بعد 15 دقيقة")
        if store.failed_logins_from(ip) >= cfg.max_failed_logins_per_source:
            store.audit(None, "login.throttled", {"by": "source"}, subject=name, ip=ip)
            raise HTTPException(429, "محاولات دخول كثيرة من هذا الجهاز، حاول بعد 15 دقيقة")
        try:
            token = auth.login(body.username, body.password)
        except AuthError as exc:
            store.audit(None, "login.failed", {}, subject=name, ip=ip)
            raise HTTPException(401, str(exc))
        store.tag_session(token, ip)
        set_session_cookie(response, token, cfg.session_hours * 3600)
        return {"ok": True}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        tok = request.cookies.get(COOKIE)
        if tok:
            u = store.user_for(tok)
            store.logout(tok)
            store.audit(u["id"] if u else None, "logout", ip=client_ip(request))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    def me(request: Request, response: Response):
        """Who is here. In the portal (FATIN_PUBLIC_CHAT=1) a first visit opens an anonymous visitor session:
        the employee already signed in to the portal, so Fatin asks for nothing more."""
        u = resolve_user(request)
        t = engine.tuning
        base = {"auth": cfg.auth, "public": cfg.public_chat, "welcome": t.welcome, "disclaimer": t.disclaimer}
        if u is None and cfg.public_chat:
            ip = client_ip(request)
            if cfg.visitors_per_source_hour and store.visitors_from(ip) >= cfg.visitors_per_source_hour:
                raise HTTPException(429, "طلبات كثيرة من هذا الجهاز، حاول بعد قليل")
            token = store.create_visitor(cfg.visitor_days, ip)
            set_session_cookie(response, token, cfg.visitor_days * 86400)
            u = store.user_for(token)
        if u is None:
            return base | {"authenticated": False}
        return base | {"authenticated": True, "username": u["username"], "display_name": u["display_name"], "role": u["role"],
                       "category": u.get("category")}

    # ---------------------------------------------------------------- chat
    @app.get("/api/systems")
    def systems(u=Depends(current_user)):
        kb = engine.current().kb
        staff = rank(u["role"]) >= rank("editor")      # how much each system holds is for the dashboard only
        return {"systems": [{"index": i, "name": n, **({"entries": kb.entry_counts[i]} if staff else {}),
                             "suggested": [kb.public_entry(j) for j in kb.suggested[i]]}
                            for i, n in enumerate(kb.systems)],
                "starters": engine.starters(), "reasons": list(REASONS), "kb_version": kb.version}

    @app.post("/api/chat")
    def chat_endpoint(body: ChatIn, u=Depends(current_user)):
        q = " ".join(body.question.split())
        if len(q) > cfg.max_question_chars:
            raise HTTPException(422, f"السؤال أطول من {cfg.max_question_chars} حرف، اختصره من فضلك")
        if store.recent_questions(u["id"]) >= cfg.rate_limit_per_minute:
            raise HTTPException(429, "أرسلت أسئلة كثيرة خلال دقيقة، انتظر قليلاً ثم حاول")
        return StreamingResponse(chat_async(engine, u["id"], q, body.conversation_id, body.context_system, body.entry_id),
                                 media_type="text/event-stream", headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"})

    # ---------------------------------------------------------------- calculators
    @app.get("/api/calculators")
    def calc_list(u=Depends(current_user)):
        return {"calculators": calculators.catalogue()}

    @app.post("/api/calculate")
    def calculate(body: CalcIn, u=Depends(current_user)):
        if len(str(body.inputs)) > 2000:
            raise HTTPException(422, "مدخلات غير صالحة")
        if body.key in calculators.CALCULATORS and not calculators.available(body.key):
            raise HTTPException(409, "هذه الحاسبة متوقفة حتى يُحدَّث نص المادة التي تعتمد عليها.")
        try:
            calculators.check_path(body.key, body.inputs)
            out = calculators.run(body.key, body.inputs)
        except calculators.CalcError as exc:
            raise HTTPException(422, str(exc)) from None
        kb = engine.current().kb
        pos = {n: i for i, n in enumerate(kb.systems)}
        for src in out["sources"]:               # the article's own text, when the knowledge base holds it
            j = (kb.article_text or {}).get((pos.get(src["system"]), src["article"]))
            src["text"] = kb.entries[j].answer if j is not None else None
            src["official"] = j is not None and kb.entries[j].source == "official"
        store.record_calc(u["id"], body.key)
        return out

    @app.post("/api/rate")
    def rate(body: RateIn, u=Depends(current_user)):
        if not store.rate_answer(u["id"], body.message_id, body.value, body.reason):
            raise HTTPException(422, "تقييم غير صالح")
        return {"ok": True}

    @app.post("/api/rate-session")
    def rate_session(body: SessionRateIn, u=Depends(current_user)):
        if not store.rate_session(u["id"], body.conversation_id, body.score, body.comment):
            raise HTTPException(422, "تقييم غير صالح")
        return {"ok": True}

    app.include_router(make_router(engine, current_user))
    app.include_router(make_forms_router(engine, current_user))
    app.mount("/static", StaticFiles(directory=WEB), name="static")

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html")

    @app.get("/admin")
    def admin_page():
        return FileResponse(WEB / "admin.html")

    return app


def app_factory():
    """Entry point for multi-worker servers: uvicorn 'fatin.api:app_factory' --factory --workers N"""
    from .config import settings
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(process)d %(levelname)s %(name)s: %(message)s")
    return create_app(settings)
