from datetime import UTC, datetime
from typing import Literal

from fastapi import FastAPI, Request, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from twerz import (
    assistant,
    bank,
    case_decisions,
    daily,
    issues,
    mail,
    objects,
    operations,
    pilot,
    platform_access,
    proof,
    results,
    review,
    tally,
    tally_imports,
    workspace_requests,
)
from twerz.access import routes
from twerz.adapters.database import database
from twerz.collections import routes as collection_routes
from twerz.config import Settings
from twerz.imports import routes as import_routes
from twerz.ledger import Clock
from twerz.telemetry import Observe
from twerz.today import routes as today_routes


class Health(BaseModel):
    status: Literal["live", "ready", "unavailable"]


def create_app(
    clock: Clock = lambda: datetime.now(UTC),
    *,
    assistant_provider: assistant.Provider | None = None,
    test_scanner: proof.Scanner | None = None,
) -> FastAPI:
    settings = Settings()
    if assistant_provider is not None and (
        settings.env != "test" or assistant_provider.transport is None
    ):
        raise ValueError("Assistant injection requires a test simulation")
    provider = assistant_provider or assistant.configured(settings.env)
    engine = database(settings)

    refresh = tally_imports.Refresh(engine, clock)
    app = FastAPI(
        title="Twerz", lifespan=refresh.lifespan if settings.local_identity else None
    )
    app.state.refresh = refresh
    objects.validate(settings.env)
    objects.configure_flags(settings.env)
    app.state.deployed = settings.env in ("staging", "production")

    @app.exception_handler(objects.Unavailable)
    async def unavailable(request: Request, exc: objects.Unavailable) -> Response:
        return Response(status_code=503)

    app.add_middleware(Observe)

    @app.get("/health/live")
    async def live() -> Health:
        return Health(status="live")

    @app.get("/health/ready", responses={503: {"model": Health}})
    def ready(response: Response) -> Health:
        try:
            with engine.connect() as connection:
                if settings.env in ("production", "staging"):
                    if connection.scalars(
                        text("select version_num from alembic_version")
                    ).all() == ["0033"]:
                        return Health(status="ready")
                elif connection.scalar(text("SELECT 1")) == 1:
                    return Health(status="ready")
        except SQLAlchemyError:
            pass
        response.status_code = 503
        return Health(status="unavailable")

    routes(app, engine, settings)
    daily.routes(app, engine, clock)
    platform_access.routes(app, engine)
    workspace_requests.routes(app, engine)
    import_routes(app, engine, clock)
    review.routes(app, engine, clock)
    if settings.env in ("local", "test"):
        if not settings.issuer:
            mail.routes(app, engine, clock)
        tally.routes(app, engine, clock)
        tally_imports.routes(app, engine, clock)
    collection_routes(app, engine, clock)
    bank.routes(app, engine, clock)
    results.routes(app, engine, clock)
    pilot.routes(app, engine, clock)
    today_routes(app, engine, clock)
    app.state.assistant = provider
    app.state.case_engine = engine
    app.state.case_clock = clock
    app.include_router(case_decisions.router)
    operations.routes(app, engine, clock)
    if test_scanner and (
        settings.env != "test" or not settings.db_name.startswith("twerz_test_")
    ):
        raise ValueError("Scanner injection requires an isolated database")
    issues.routes(app, engine, clock, test_scanner or proof.local_scan)
    return app
