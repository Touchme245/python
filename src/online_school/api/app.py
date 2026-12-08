from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from online_school.analysis_service import AnalyzerFactory
from online_school.logging_utils import configure_logging

from . import models
from .container import AppContainer
from .database import Base, make_engine, make_session_factory
from .errors import ApiError
from .routes import router
from .settings import ApiSettings


def create_app(
    settings: ApiSettings | None = None,
    extra_factories: Mapping[str, AnalyzerFactory] | None = None,
    crash_hook: Callable[[str], None] | None = None,
) -> FastAPI:
    selected = settings or ApiSettings.from_env()
    configure_logging(selected.log_level, selected.log_format)
    logging.getLogger("online_school").setLevel(selected.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(selected.database_url)
        container: AppContainer | None = None
        try:
            if selected.create_schema:
                Base.metadata.create_all(engine)
            session_factory = make_session_factory(engine)
            container = AppContainer(
                selected,
                engine,
                session_factory,
                extra_factories=extra_factories,
                crash_hook=crash_hook,
            )
            container.seed_assignments()
            app.state.container = container
            container.executor.start()
            await container.executor.recover()
            yield
        finally:
            if container is not None:
                await container.executor.stop()
                container.close()
            else:
                engine.dispose()

    app = FastAPI(
        title="Online School Analysis API",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.include_router(router)

    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Некорректный запрос",
                    "details": exc.errors(),
                }
            },
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error_handler(
        request: Request, exc: SQLAlchemyError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": "DATABASE_UNAVAILABLE",
                    "message": "База данных временно недоступна",
                }
            },
        )

    return app


def main() -> None:
    import uvicorn

    uvicorn.run(
        "online_school.api.app:create_app",
        factory=True,
        host="0.0.0.0",
        port=8000,
    )


if __name__ == "__main__":
    main()
