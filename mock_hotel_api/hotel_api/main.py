"""FastAPI application for the Mock Hotel API."""

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from hotel_api import __version__
from hotel_api.api import health, v1
from hotel_api.catalog import Catalog, load_catalog
from hotel_api.config import get_settings


def create_app(catalog: Catalog | None = None) -> FastAPI:
    # A missing or malformed seed file raises CatalogError here, so the service never starts empty.
    catalog = catalog or load_catalog(get_settings().catalog_path)

    app = FastAPI(
        title="Mock Hotel API",
        description=(
            "Read-only data of a fictional hotel company for the AI Evaluation Service. "
            "It never creates or changes bookings. Every response contains `data_version`."
        ),
        version=__version__,
    )
    app.state.catalog = catalog

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            {"detail": exc.detail, "data_version": catalog.data_version},
            status_code=exc.status_code,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            {"detail": jsonable_encoder(exc.errors()), "data_version": catalog.data_version},
            status_code=422,
        )

    app.include_router(health.router)
    app.include_router(v1.router)
    return app


app = create_app()
