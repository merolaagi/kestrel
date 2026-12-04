"""Kestrel: AI usage governance. App factory, middleware, scheduled agents, health checks."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from .accounts import router as accounts
from .governance_api import api as governance, public as governance_public
from .sso import router as sso
from .integrations.routes import router as integrations
from .studio_api import api as studio, apps as hosted_apps
from .collab_api import api as collab
from .academy import api as academy
from .insight import api as insight
from .drill import api as drill
from .desktop import api as desktop
from .voice import api as voice
from .files import api as files_api
from .sources import api as sources_api
from .lab_api import api as lab
from .lab_evolve import api as lab_evolve
from .api import api
from . import vixmode
from .config import ROOT, settings
from .db import SessionLocal, engine
from .gateway.router import router as gateway

__version__ = (ROOT / "VERSION").read_text().strip() if (ROOT / "VERSION").exists() else "dev"
log = logging.getLogger("kestrel")
STATIC = ROOT / "static"
# vix mode: the origins allowed to show Kestrel in a frame (vix's Agent lab), space separated
FRAME_ANCESTORS = " ".join(o for o in __import__("os").environ.get("KESTREL_FRAME_ANCESTORS", "").split()
                           if __import__("re").fullmatch(r"https?://[A-Za-z0-9.\-]+(:\d+)?", o))
FRAME_CSP = ("'self' " + FRAME_ANCESTORS) if FRAME_ANCESTORS else "'none'"


def migrate() -> None:
    from alembic import command
    from alembic.config import Config
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(cfg, "head")


async def scout_loop() -> None:
    """Reads its interval from Settings each cycle, so changes apply without a restart."""
    from . import settings_store as S
    from .agents import scout
    await asyncio.sleep(10)
    last = 0.0
    while True:
        every = int(S.get("scout_interval_min"))
        if every > 0 and time.monotonic() - last >= every * 60:
            last = time.monotonic()
            try:
                with SessionLocal() as db:
                    if db.scalar(text("select count(*) from companies")):
                        from . import finops, sentinels
                        ar = await asyncio.to_thread(scout.run, db, None)
                        log.info("scheduled scout: %s", ar.summary)
                        for fn in (finops.run, sentinels.run_compliance, sentinels.run_lookout):
                            r2 = await asyncio.to_thread(fn, db, None)
                            log.info("scheduled %s: %s", r2.agent, r2.summary)
                        await post_new_findings(ar.started_at)
            except Exception:  # noqa: BLE001
                log.exception("scheduled scout failed")
        try:
            from .governance_api import sync_all_due
            if await sync_all_due():
                log.info("vendor connectors synced")
        except Exception:  # noqa: BLE001
            log.exception("connector sync failed")
        try:
            from .studio_api import run_due_schedules
            n = await run_due_schedules()
            if n:
                log.info("ran %d scheduled builds", n)
        except Exception:  # noqa: BLE001
            log.exception("schedules failed")
        try:
            from .crew.engine import briefs_due
            if await briefs_due():
                log.info("conductor briefs posted")
        except Exception:  # noqa: BLE001
            log.exception("briefs failed")
        await asyncio.sleep(30)


async def post_new_findings(since) -> None:
    """Send findings Scout just filed to each company's Slack/Teams alert channels."""
    from .integrations import notify
    from .models import Finding
    with SessionLocal() as db:
        rows = [(f.company_id, f.title, f.body) for f in db.scalars(
            __import__("sqlalchemy").select(Finding).where(Finding.ts >= since, Finding.company_id.isnot(None)).limit(50))]
    for cid, title, body in rows:
        await notify.finding(cid, title, body[:1500])
    from .crew import engine as CE
    by_co: dict = {}
    for cid, title, _ in rows:
        by_co.setdefault(cid, []).append(title)
    for cid, titles in by_co.items():
        with SessionLocal() as db:
            ch = CE.command_channel(db, cid)
            p = CE.create_post(db, ch, "New findings from the sentinels:\n" + "\n".join("• " + t for t in titles[:8]),
                               "crew", crew_key="command")
            db.commit()
            pid = p.id
        await CE.mirror_out(pid)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    migrate()
    from .seed import bootstrap
    bootstrap()
    vixmode.bootstrap()
    task = asyncio.create_task(scout_loop()) if not settings.disable_scheduler else None
    log.info("Kestrel %s ready on %s:%s (%s)", __version__, settings.host, settings.port, settings.env)
    yield
    if task:
        task.cancel()
    from .desktop import HUB      # let desktop long-polls return now, so shutdown does not wait on them
    for d in HUB.values():
        if d.wake:
            d.wake.set()


def create_app() -> FastAPI:
    app = FastAPI(title="Kestrel", version=__version__, lifespan=lifespan,
                  docs_url=None if settings.is_prod else "/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.middleware("http")
    async def frame(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        t0 = time.monotonic()
        try:
            resp = await call_next(request)
        except Exception:  # noqa: BLE001
            log.exception("unhandled error rid=%s %s %s", rid, request.method, request.url.path)
            resp = JSONResponse({"detail": "Internal error", "request_id": rid}, status_code=500)
        resp.headers["X-Request-Id"] = rid
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        if not FRAME_ANCESTORS:
            resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if not request.url.path.startswith(("/v1", "/apps/")):
            resp.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; frame-src 'self'; "
                "frame-ancestors " + FRAME_CSP + "; base-uri 'none'; form-action 'self'")
        if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
            resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if request.url.path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-cache"  # revalidate (ETag) so a new release is never mixed with old files
        if request.url.path.startswith(("/api", "/v1")):
            log.info("%s %s %s %dms rid=%s", request.method, request.url.path, resp.status_code,
                     (time.monotonic() - t0) * 1000, rid)
        return resp

    @app.exception_handler(RequestValidationError)
    async def _val(request: Request, exc: RequestValidationError):
        msgs = [f"{'.'.join(str(x) for x in e.get('loc', [])[1:]) or 'body'}: {e.get('msg')}" for e in exc.errors()]
        return JSONResponse({"detail": "; ".join(msgs)[:600]}, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"ok": True, "version": __version__}

    @app.get("/readyz", include_in_schema=False)
    def readyz():
        try:
            with engine.connect() as c:
                c.execute(text("select 1"))
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"ok": False, "error": type(e).__name__}, status_code=503)

    app.include_router(accounts)
    app.include_router(vixmode.router)
    app.include_router(sso)
    app.include_router(governance)
    app.include_router(governance_public)
    app.include_router(studio)
    app.include_router(collab)
    app.include_router(academy)
    app.include_router(insight)
    app.include_router(drill)
    app.include_router(desktop)
    app.include_router(voice)
    app.include_router(files_api)
    app.include_router(sources_api)
    app.include_router(lab)
    app.include_router(lab_evolve)
    app.include_router(hosted_apps)
    app.include_router(integrations)
    app.include_router(api)
    app.include_router(gateway)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    import re as _re
    from fastapi.responses import HTMLResponse

    @app.get("/", include_in_schema=False)
    def index():
        """index.html with every /static asset stamped with the release, so browsers and the tunnel fetch new files."""
        html = (STATIC / "index.html").read_text()
        html = _re.sub(r'(/static/[\w.-]+\.(?:js|css))"', rf'\1?v={__version__}"', html)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get("/download", include_in_schema=False)
    def download_page():
        """Kestrel Desktop download page. The page is public; the files behind it need a signed-in account."""
        html = (STATIC / "download.html").read_text()
        html = _re.sub(r'(/static/[\w.-]+\.(?:js|css))"', rf'\1?v={__version__}"', html)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
