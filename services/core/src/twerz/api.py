from typing import Literal

from fastapi import FastAPI, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from twerz.access import routes
from twerz.adapters.database import database
from twerz.config import Settings


class Health(BaseModel):
    status: Literal["live", "ready", "unavailable"]


def create_app() -> FastAPI:
    settings = Settings()
    engine = database(settings)
    app = FastAPI(title="VasooliGuard")

    @app.get("/health/live")
    async def live() -> Health:
        return Health(status="live")

    @app.get("/health/ready", responses={503: {"model": Health}})
    def ready(response: Response) -> Health:
        try:
            with engine.connect() as connection:
                if connection.scalar(text("SELECT 1")) == 1:
                    return Health(status="ready")
        except SQLAlchemyError:
            pass
        response.status_code = 503
        return Health(status="unavailable")

    routes(app, engine, settings)
    return app
