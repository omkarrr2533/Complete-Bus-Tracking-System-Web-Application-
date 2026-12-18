import asyncio
from contextlib import asynccontextmanager, suppress
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm.exc import StaleDataError
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import auth, fleet, planner, tracking
from .config import Settings
from .db import DB, Route, database, now

STATIC = Path(__file__).resolve().parents[1] / "static"
CSP = (
    "default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; "
    "form-action 'self'; script-src 'self' https://unpkg.com https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://unpkg.com https://fonts.googleapis.com https://cdnjs.cloudflare.com; "
    "font-src 'self' https://fonts.gstatic.com https://cdnjs.cloudflare.com; "
    "img-src 'self' data: blob: https:; connect-src 'self' https://router.project-osrm.org"
)


def error(request, status, message, *, headers=None, **extra):
    data = dict(
        status=status,
        error=HTTPStatus(status).phrase,
        message=message,
        timestamp=now().isoformat(),
        path=request.url.path,
    )
    data.update(extra)
    return JSONResponse(data, status_code=status, headers=headers)


@asynccontextmanager
async def lifespan(app):
    with app.state.db() as db:
        db.execute(select(Route.id).limit(1))  # fail fast on missing migrations
    maintenance = asyncio.create_task(app.state.hub.maintain())
    try:
        yield
    finally:
        maintenance.cancel()
        with suppress(asyncio.CancelledError):
            await maintenance
        app.state.db.kw["bind"].dispose()


def create_app(settings=None):
    settings = settings or Settings.load()
    app = FastAPI(
        title="CityBus Tracker",
        version="1.0",
        lifespan=lifespan,
        docs_url=None if settings.production else "/swagger-ui.html",
        redoc_url=None,
        openapi_url=None if settings.production else "/openapi.json",
    )
    app.state.settings = settings
    app.state.db = database(settings.database_url)
    app.state.limiter = auth.LoginLimiter()
    app.state.planner = planner.Planner()
    app.state.hub = tracking.Hub(app.state.db)
    hosts = (
        [urlsplit(settings.origin).hostname] if settings.production else ["localhost", "127.0.0.1"]
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)

    @app.middleware("http")
    async def web_security(request, call_next):
        headers = request.headers
        if (
            settings.production
            and request.url.scheme != "https"
            and request.url.path != "/actuator/health"
        ):
            return error(request, 403, "HTTPS required")
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = headers.get("origin")
            if origin is not None and not settings.allowed_origin(origin, headers.get("host")):
                return error(request, 403, "Untrusted origin")
            if headers.get("x-citybus-portal") and not origin:
                return error(request, 403, "Missing browser origin")
            length = headers.get("content-length", "0")
            if (
                "transfer-encoding" in headers
                or not length.isdigit()
                or len(length) > 8
                or int(length) > 262144
            ):
                return error(request, 413, "Send a fixed-length request of at most 256 KiB")
            if (
                int(length)
                and headers.get("content-type", "").split(";")[0].lower() != "application/json"
            ):
                return error(request, 415, "Use application/json")
        response = await call_next(request)
        response.headers.update(
            {
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "same-origin",
                "Permissions-Policy": "geolocation=(self)",
            }
        )
        if request.url.path != "/swagger-ui.html":
            response.headers["Content-Security-Policy"] = CSP
        if request.url.path.startswith(("/api/", "/actuator/")):
            response.headers["Cache-Control"] = "no-store"
        if settings.production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return error(request, exc.status_code, exc.detail, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation(request, exc):
        fields = [
            {"field": ".".join(map(str, e["loc"][1:])), "message": e["msg"]}
            for e in exc.errors()[:30]
        ]
        return error(
            request,
            400,
            "Check the submitted fields",
            error="Validation Failed",
            fieldErrors=fields,
        )

    @app.exception_handler(StaleDataError)
    @app.exception_handler(IntegrityError)
    async def conflict(request, exc):
        return error(request, 409, "Duplicate or conflicting record. Refresh and try again.")

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request, exc):
        return error(request, 503, "Database unavailable")

    @app.get("/actuator/health")
    def health(db: DB):
        db.execute(select(Route.id).limit(1))
        return {"status": "UP"}

    @app.get("/actuator/info")
    async def info():
        return {"name": "CityBus Tracker", "version": app.version}

    @app.get("/actuator/metrics", dependencies=[Depends(auth.admin)])
    async def metrics(request: Request):
        hub = request.app.state.hub
        return {
            "citybus.ws.riders": sum(p.rider for p in hub.peers),
            "citybus.ws.drivers": len(hub.drivers),
            "citybus.live.buses": len(hub.positions()),
            "citybus.ws.messages.in": hub.counts["in"],
            "citybus.ws.messages.out": hub.counts["out"],
            "citybus.ws.location.pings": hub.counts["pings"],
        }

    for router in (auth.router, fleet.public, fleet.staff, planner.router, tracking.router):
        app.include_router(router)

    @app.get("/", include_in_schema=False)
    async def home():
        return FileResponse(STATIC / "index.html")

    @app.get("/driver", include_in_schema=False)
    async def driver():
        return FileResponse(STATIC / "driver.html")

    @app.get("/admin", include_in_schema=False)
    async def console():
        return FileResponse(STATIC / "admin.html")

    app.mount("/", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
