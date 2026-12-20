"""Read-only hotel data behind the tools (the mock hotel API seam).

`HotelData` is the interface the tool executor depends on. `FixtureHotelData`
serves it from a catalog JSON file now; a client of the real Mock Hotel API
(SCRUM-77) can replace it later without touching the callers.
"""
import copy
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from pydantic import BaseModel, ConfigDict

CATALOG_FILE = Path(__file__).parent / "data" / "catalog.json"

# Weekend nights are matched with date.weekday(), not a formatted day name,
# because formatted names depend on the process locale.
_WEEKDAYS = {
    "Monday": 0, "Tuesday": 1, "Wednesday": 2, "Thursday": 3,
    "Friday": 4, "Saturday": 5, "Sunday": 6,
}
_WEEKDAY_NAMES = {number: name for name, number in _WEEKDAYS.items()}


class ToolError(Exception):
    """An unknown ID or an impossible request. The message names the ID, never transcript text."""


class ProductSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    product_id: str
    room_name: str
    rate_plan_name: str


@runtime_checkable
class HotelData(Protocol):
    """Read-only hotel lookups.

    Error contract: adapters must raise `ToolError` for unknown IDs and other expected lookup
    failures (e.g. HTTP 404 or an invalid ID). Any other exception aborts the run.
    """

    company_name: str
    catalog_version: str

    async def list_products(self) -> tuple[ProductSummary, ...]: ...

    async def get_product(self, product_id: str) -> dict[str, Any]: ...

    async def get_availability(
        self, product_id: str, arrival: date, departure: date
    ) -> dict[str, Any]: ...

    async def get_procedure(self, call_type: str) -> dict[str, Any]: ...


class FixtureHotelData:
    """HotelData served from a catalog dict."""

    def __init__(self, catalog: dict[str, Any]) -> None:
        self._catalog = catalog
        self._products = {p["product_id"]: p for p in catalog["products"]}
        self.company_name: str = catalog["company"]["name"]
        self.catalog_version: str = catalog["catalog_version"]

    def _lookup(self, product_id: str) -> tuple[dict, dict, dict]:
        product = self._products.get(product_id)
        if product is None:
            raise ToolError(f"Unknown product_id: {product_id}")
        room = self._catalog["room_types"][product["room_type"]]
        plan = self._catalog["rate_plans"][product["rate_plan"]]
        return product, room, plan

    async def list_products(self) -> tuple[ProductSummary, ...]:
        summaries = []
        for product_id in self._products:
            _, room, plan = self._lookup(product_id)
            summaries.append(
                ProductSummary(
                    product_id=product_id, room_name=room["name"], rate_plan_name=plan["name"]
                )
            )
        return tuple(summaries)

    async def get_product(self, product_id: str) -> dict[str, Any]:
        product, room, plan = self._lookup(product_id)
        factor = 1 - plan["discount_percent"] / 100
        rules = self._catalog["pricing_rules"]
        return {
            "product_id": product_id,
            "room_type": product["room_type"],
            "room_name": room["name"],
            "view": room["view"],
            "max_guests": room["max_guests"],
            "rate_plan": product["rate_plan"],
            "rate_plan_name": plan["name"],
            "weekday_price_per_night": round(room["weekday_price"] * factor),
            "weekend_price_per_night": round(room["weekend_price"] * factor),
            "weekend_nights": list(rules["weekend_nights"]),
            "currency": self._catalog["company"]["currency"],
            "breakfast_included": plan["breakfast_included"],
            "breakfast_addon_per_person_per_night": rules["breakfast_addon_per_person_per_night"],
            "cancellation": plan["cancellation"],
            "modification": plan["modification"],
        }

    async def get_availability(
        self, product_id: str, arrival: date, departure: date
    ) -> dict[str, Any]:
        # Date order and the night limit are checked by the tool argument model.
        _, room, plan = self._lookup(product_id)
        factor = 1 - plan["discount_percent"] / 100
        weekend_days = {_WEEKDAYS[name] for name in self._catalog["pricing_rules"]["weekend_nights"]}
        nights = []
        total = 0
        for offset in range(max((departure - arrival).days, 0)):
            night = arrival + timedelta(days=offset)
            is_weekend = night.weekday() in weekend_days
            price = round((room["weekend_price"] if is_weekend else room["weekday_price"]) * factor)
            nights.append(
                {
                    "night_of": night.isoformat(),
                    "weekday": _WEEKDAY_NAMES[night.weekday()],
                    "weekend": is_weekend,
                    "price": price,
                    "available": night.isoformat() not in room["sold_out_nights"],
                }
            )
            total += price
        return {
            "product_id": product_id,
            "arrival_date": arrival.isoformat(),
            "departure_date": departure.isoformat(),
            "nights": nights,
            "all_nights_available": all(n["available"] for n in nights),
            "total_price_one_room": total,
            "currency": self._catalog["company"]["currency"],
        }

    async def get_procedure(self, call_type: str) -> dict[str, Any]:
        procedures = self._catalog["procedures"]
        if call_type not in procedures:
            raise ToolError(f"Unknown call_type: {call_type}")
        # A copy, so a caller that edits the result cannot change the shared catalog.
        return {"call_type": call_type, "required_steps": copy.deepcopy(procedures[call_type])}


def load_fixture(path: Path = CATALOG_FILE) -> FixtureHotelData:
    return FixtureHotelData(json.loads(path.read_text(encoding="utf-8")))


def _without_version(body: dict[str, Any]) -> dict[str, Any]:
    data = dict(body)
    data.pop("data_version", None)
    return data


class HttpHotelData:
    """HotelData served by the Mock Hotel API."""

    def __init__(self, base_url: str, *, company_name: str, timeout_s: float = 10) -> None:
        self._base_url = base_url.rstrip("/")
        self.company_name = company_name
        self._timeout_s = timeout_s
        listing = self._get("/v1/products")
        self.catalog_version = str(listing.get("data_version") or "v1")

    def _get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        if params:
            url = f"{url}?{urlencode(params)}"
        try:
            with urlopen(url, timeout=self._timeout_s) as response:
                body = json.loads(response.read().decode())
        except HTTPError as exc:
            raw = exc.read().decode()
            if exc.code == 404:
                try:
                    detail = json.loads(raw).get("detail", raw)
                except json.JSONDecodeError:
                    detail = raw
                raise ToolError(str(detail)) from exc
            raise RuntimeError(f"Mock Hotel API HTTP {exc.code}") from exc
        except URLError as exc:
            raise RuntimeError(f"Mock Hotel API unreachable: {exc}") from exc
        if not isinstance(body, dict):
            raise RuntimeError("Mock Hotel API returned an unexpected body")
        return body

    async def list_products(self) -> tuple[ProductSummary, ...]:
        products = self._get("/v1/products").get("products") or []
        return tuple(
            ProductSummary(
                product_id=item["product_id"],
                room_name=item["room_name"],
                rate_plan_name=item["rate_plan_name"],
            )
            for item in products
        )

    async def get_product(self, product_id: str) -> dict[str, Any]:
        return _without_version(self._get(f"/v1/products/{product_id}"))

    async def get_availability(
        self, product_id: str, arrival: date, departure: date
    ) -> dict[str, Any]:
        return _without_version(
            self._get(
                f"/v1/products/{product_id}/availability",
                params={
                    "arrival_date": arrival.isoformat(),
                    "departure_date": departure.isoformat(),
                },
            )
        )

    async def get_procedure(self, call_type: str) -> dict[str, Any]:
        return _without_version(self._get(f"/v1/procedures/{call_type}"))


def load_hotel() -> HotelData:
    from app.config import get_settings

    settings = get_settings()
    if settings.mock_hotel_url:
        return HttpHotelData(
            settings.mock_hotel_url, company_name=settings.hotel_company_name
        )
    return load_fixture()
