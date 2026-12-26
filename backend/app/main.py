"""App factory. Run with: uv run uvicorn app.main:create_app --factory --reload"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from app.api.routes import auth, cart, catalogue, checkout, conversations, eval, me, meta, tracking
from app.chat.factory import build_genie
from app.chat.runner import TurnRunner
from app.chat.weather import Weather
from app.core.clock import Clock, SystemClock
from app.core.config import Settings, get_settings
from app.core.db import WaitingLine, create_db_engine, create_session_factory
from app.core.dbguard import check_database_target
from app.core.deploy import check_production
from app.core.errors import install_error_handlers
from app.core.ratelimit import RateLimiter
from app.core.security import Passwords
from app.genie.agent import Genie
from app.mcp.server import build_mcp_server
from app.services.tracking import OrderFeed


class MCPEndpoint:
    """ASGI endpoint for exactly /mcp (no trailing-slash redirect). It forwards to the MCP HTTP app built
    by the current lifespan: the SDK's session manager can run only once, so each lifespan builds a
    fresh one (tests start and stop the app many times)."""

    def __init__(self, app: FastAPI) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        inner = getattr(self.app.state, "mcp_http", None)
        if inner is None:
            response = JSONResponse({"error": {"code": "UNAVAILABLE", "message": "MCP is starting."}}, 503)
            await response(scope, receive, send)
            return
        await inner(scope, receive, send)


def create_app(
    settings: Settings | None = None,
    clock: Clock | None = None,
    genie: Genie | None = None,
    weather: Weather | None = None,
) -> FastAPI:
    """`genie`: tests pass one with a scripted model; otherwise `build_genie` decides (no model unless
    GENIE_LLM_ENABLED is set). `weather`: the same, for WEATHER_ENABLED."""
    settings = settings or get_settings()
    check_database_target(settings)  # before any connection: fail closed on an accidental remote DB
    check_production(settings)  # production: TLS to the database, a public /mcp host, explicit CORS
    engine = create_db_engine(settings.sqlalchemy_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        mcp_http = mcp_server.streamable_http_app(
            # Stateless: no Mcp-Session-Id, any worker can answer any request; plain JSON replies.
            stateless_http=True,
            json_response=True,
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=settings.mcp_allowed_host_list,
                allowed_origins=settings.mcp_allowed_origin_list,
            ),
        )
        app.state.line = WaitingLine()  # it belongs to the event loop it is used in
        app.state.order_feed.start()
        async with mcp_server.session_manager.run():
            app.state.mcp_http = mcp_http
            app.state.runner = TurnRunner(
                asgi_app=app,
                genie=app.state.genie,
                session_factory=app.state.session_factory,
                clock=app.state.clock,
                mcp_url=settings.genie_mcp_url,
                enforce_hours=settings.enforce_opening_hours,
                weather=weather or (Weather() if settings.weather_enabled else None),
            )
            try:
                yield
            finally:
                await app.state.runner.shutdown()  # running turns are recorded as interrupted
                app.state.runner = None
                app.state.mcp_http = None
                app.state.order_feed.stop()
        engine.dispose()

    app = FastAPI(title="Twiggy Commerce API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)
    app.state.line = WaitingLine()
    app.state.passwords = Passwords(settings.password_hash_profile)
    app.state.rate_limiter = RateLimiter()
    app.state.clock = clock or SystemClock()
    app.state.order_feed = OrderFeed(app.state.session_factory, app.state.clock)
    app.state.genie = genie or build_genie(settings)
    app.state.runner = None
    app.state.started_at = None  # when this process first passed the readiness check (GET /startup)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Mcp-Session-Id",
            "Mcp-Protocol-Version",
            "Last-Event-ID",
            "Idempotency-Key",
        ],
        expose_headers=["Mcp-Session-Id", "X-Turn-Id"],
    )
    install_error_handlers(app)
    for router in (
        meta.router,
        auth.router,
        me.router,
        eval.router,
        catalogue.router,
        cart.router,
        tracking.router,  # before /api/orders/{order_id}
        checkout.router,
        conversations.router,
        conversations.restrictions_router,
    ):
        app.include_router(router)

    mcp_server = build_mcp_server(app.state)
    app.router.routes.append(Route("/mcp", endpoint=MCPEndpoint(app)))
    return app
