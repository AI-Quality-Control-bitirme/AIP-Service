"""Read-only endpoints of the v1 contract (`openapi/v1.json`). There are no write endpoints."""

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from hotel_api.api.deps import get_catalog
from hotel_api.catalog import Catalog, NotFoundError
from hotel_api.schemas import Availability, Error, Procedure, Product, ProductList

MAX_NIGHTS = 30

router = APIRouter(
    prefix="/v1",
    tags=["v1"],
    responses={
        status.HTTP_404_NOT_FOUND: {"model": Error, "description": "Unknown product ID or call type."},
        422: {"model": Error, "description": "Invalid input."},
    },
)


def _versioned(catalog: Catalog, body: dict[str, Any]) -> dict[str, Any]:
    return {"data_version": catalog.data_version, **body}


def _not_found(exc: NotFoundError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.get("/products", response_model=ProductList, summary="list_products")
def list_products(catalog: Catalog = Depends(get_catalog)) -> dict[str, Any]:
    """All catalog products, so the precheck can map the rooms and rate plans discussed to product IDs."""
    return _versioned(catalog, {"products": catalog.list_products()})


@router.get("/products/{product_id}", response_model=Product, summary="get_product")
def get_product(product_id: str, catalog: Catalog = Depends(get_catalog)) -> dict[str, Any]:
    """Room type and rate plan of a product: prices, breakfast, cancellation and modification terms."""
    try:
        return _versioned(catalog, catalog.get_product(product_id))
    except NotFoundError as exc:
        raise _not_found(exc) from exc


@router.get("/products/{product_id}/availability", response_model=Availability, summary="get_availability")
def get_availability(
    product_id: str,
    arrival_date: date = Query(description="First night, YYYY-MM-DD."),
    departure_date: date = Query(description="Day of departure (exclusive), YYYY-MM-DD."),
    catalog: Catalog = Depends(get_catalog),
) -> dict[str, Any]:
    """Availability and price of each night; Friday and Saturday nights use the weekend price."""
    if departure_date <= arrival_date:
        raise HTTPException(status_code=422, detail="departure_date must be after arrival_date")
    if (departure_date - arrival_date).days > MAX_NIGHTS:
        raise HTTPException(status_code=422, detail=f"the stay may be at most {MAX_NIGHTS} nights")
    try:
        return _versioned(catalog, catalog.get_availability(product_id, arrival_date, departure_date))
    except NotFoundError as exc:
        raise _not_found(exc) from exc


@router.get("/procedures/{call_type}", response_model=Procedure, summary="get_procedure")
def get_procedure(call_type: str, catalog: Catalog = Depends(get_catalog)) -> dict[str, Any]:
    """Mandatory procedure steps for a call type (enquiry, booking, date_change, cancellation, complaint)."""
    try:
        return _versioned(catalog, catalog.get_procedure(call_type))
    except NotFoundError as exc:
        raise _not_found(exc) from exc
