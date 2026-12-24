"""Read-only company catalog behind the tools.

`CatalogData` is the interface the tool executor depends on. `FixtureCatalogData`
serves it from a catalog JSON file and `HttpCatalogData` from the company API
at the addresses the company gave its tools.
"""
import copy
import json
from collections.abc import Collection, Mapping
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Protocol, runtime_checkable
from urllib.parse import quote, urlencode, urlsplit

from pydantic import BaseModel, ConfigDict

from app.http_json import HttpStatusError, HttpUnavailableError, get_json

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
    # A company API on data version v1 does not send these two.
    hotel_id: str | None = None
    hotel_name: str | None = None
    room_name: str
    rate_plan_name: str


@runtime_checkable
class CatalogData(Protocol):
    """Read-only company catalog lookups.

    Error contract: adapters must raise `ToolError` for unknown IDs and other expected lookup
    failures (HTTP 404 and 422). Any other exception aborts the run; nothing is tried again.
    """

    company_name: str
    catalog_version: str
    tools: frozenset[str]  # the tools that can answer

    async def list_products(self) -> tuple[ProductSummary, ...]: ...

    async def get_product(self, product_id: str) -> dict[str, Any]: ...

    async def get_availability(
        self, product_id: str, arrival: date, departure: date, *, adults: int | None = None,
        child_ages: list[int] | None = None,
    ) -> dict[str, Any]: ...

    async def get_hotel(self, hotel_id: str) -> dict[str, Any]: ...

    async def get_procedure(self, call_type: str) -> dict[str, Any]: ...


class FixtureCatalogData:
    """CatalogData served from a catalog dict."""

    def __init__(self, catalog: dict[str, Any]) -> None:
        self._catalog = catalog
        self._products = {p["product_id"]: p for p in catalog["products"]}
        self.company_name: str = catalog["agency"]["name"]
        self.catalog_version: str = catalog["catalog_version"]
        self.tools = frozenset({"get_product", "get_availability", "get_hotel", "get_procedure"})

    def _lookup(self, product_id: str) -> tuple[dict, dict, dict, dict]:
        product = self._products.get(product_id)
        if product is None:
            raise ToolError(f"Unknown product_id: {product_id}")
        room = self._catalog["room_types"][product["room_type"]]
        plan = self._catalog["rate_plans"][product["rate_plan"]]
        hotel = self._catalog["hotels"][room["hotel_id"]]
        return product, hotel, room, plan

    async def list_products(self) -> tuple[ProductSummary, ...]:
        summaries = []
        for product_id in self._products:
            _, hotel, room, plan = self._lookup(product_id)
            summaries.append(
                ProductSummary(
                    product_id=product_id,
                    hotel_id=room["hotel_id"],
                    hotel_name=hotel["name"],
                    room_name=room["name"],
                    rate_plan_name=plan["name"],
                )
            )
        return tuple(summaries)

    async def get_product(self, product_id: str) -> dict[str, Any]:
        product, hotel, room, plan = self._lookup(product_id)
        factor = 1 - plan["discount_percent"] / 100
        rules = self._catalog["pricing_rules"]
        return {
            "product_id": product_id,
            "hotel_id": room["hotel_id"],
            "hotel_name": hotel["name"],
            "region": hotel["region"],
            "room_type": product["room_type"],
            "room_name": room["name"],
            "view": room["view"],
            "max_guests": room["max_guests"],
            "rate_plan": product["rate_plan"],
            "rate_plan_name": plan["name"],
            "weekday_price_per_night": round(room["weekday_price"] * factor),
            "weekend_price_per_night": round(room["weekend_price"] * factor),
            "weekend_nights": list(rules["weekend_nights"]),
            "currency": self._catalog["agency"]["currency"],
            "breakfast_included": plan["breakfast_included"],
            "breakfast_addon_per_person_per_night": rules["breakfast_addon_per_person_per_night"],
            "cancellation": plan["cancellation"],
            "modification": plan["modification"],
        }

    async def get_availability(
        self, product_id: str, arrival: date, departure: date, *, adults: int | None = None,
        child_ages: list[int] | None = None,
    ) -> dict[str, Any]:
        # Date order and the night limit are checked by the tool argument model.
        _, _, room, plan = self._lookup(product_id)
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
            "currency": self._catalog["agency"]["currency"],
        }

    async def get_hotel(self, hotel_id: str) -> dict[str, Any]:
        hotel = self._catalog["hotels"].get(hotel_id)
        if hotel is None:
            raise ToolError(f"Unknown hotel_id: {hotel_id}")
        return {
            "hotel_id": hotel_id,
            "hotel_name": hotel["name"],
            "region": hotel["region"],
            "facilities": list(hotel["facilities"]),
        }

    async def get_procedure(self, call_type: str) -> dict[str, Any]:
        procedures = self._catalog["procedures"]
        if call_type not in procedures:
            raise ToolError(f"Unknown call_type: {call_type}")
        # A copy, so a caller that edits the result cannot change the shared catalog.
        return {"call_type": call_type, "required_steps": copy.deepcopy(procedures[call_type])}


def load_fixture(path: Path = CATALOG_FILE) -> FixtureCatalogData:
    return FixtureCatalogData(json.loads(path.read_text(encoding="utf-8")))


class HttpCatalogData:
    """CatalogData served by the company's API, at the addresses the company gave its tools.

    An address is a template such as `https://catalog.example/v1/products/{product_id}`. The part
    before the braces is the list of the products. A company admin types the addresses, so a
    private address is refused unless its `host:port` is in `private_hosts`.
    """

    def __init__(
        self,
        endpoints: Mapping[str, str],
        *,
        company_name: str,
        private_hosts: Collection[str] = (),
        timeout_s: float = 10,
    ) -> None:
        self._endpoints = dict(endpoints)
        self._private_hosts = private_hosts
        self._timeout_s = timeout_s
        self.tools = frozenset(self._endpoints)
        self.company_name = company_name
        self.catalog_version = "unknown"  # known after the first answer that carries a data_version

    async def _get(self, url: str) -> dict[str, Any]:
        parts = urlsplit(url)
        host = f"{parts.hostname}:{parts.port or (443 if parts.scheme == 'https' else 80)}"
        try:
            body = await get_json(url, timeout_s=self._timeout_s, public_only=host not in self._private_hosts)
        except HttpStatusError as exc:
            if exc.status == 404:
                raise ToolError(exc.detail or "not found") from None
            if exc.status == 422:
                raise ToolError(exc.detail or "the company API refused the input") from None
            raise RuntimeError(f"company API HTTP {exc.status}") from None
        except HttpUnavailableError as exc:
            raise RuntimeError(f"company API unavailable: {exc}") from None
        self._check_version(body.pop("data_version", None))
        return body

    def _check_version(self, version: Any) -> None:
        """One evaluation must not judge a call with two versions of the prices."""
        if version is None:
            return
        if self.catalog_version == "unknown":
            self.catalog_version = str(version)
        elif self.catalog_version != str(version):
            raise RuntimeError(
                f"company data changed during the evaluation: {self.catalog_version!r}, then {str(version)!r}"
            )

    async def _call(self, tool: str, value: str, query: str = "") -> dict[str, Any]:
        if tool not in self._endpoints:
            raise ToolError(f"The company has no address for {tool}")
        before, _, rest = self._endpoints[tool].partition("{")
        url = before + quote(value, safe="") + rest.partition("}")[2]
        return await self._get(f"{url}?{query}" if query else url)

    async def list_products(self) -> tuple[ProductSummary, ...]:
        template = self._endpoints.get("get_product") or self._endpoints.get("get_availability")
        if template is None:
            return ()
        body = await self._get(template.partition("{")[0].rstrip("/"))
        return tuple(ProductSummary.model_validate(item) for item in body.get("products") or [])

    async def get_product(self, product_id: str) -> dict[str, Any]:
        return await self._call("get_product", product_id)

    async def get_availability(
        self, product_id: str, arrival: date, departure: date, *, adults: int | None = None,
        child_ages: list[int] | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"arrival_date": arrival.isoformat(), "departure_date": departure.isoformat()}
        if adults:
            params.update(adults=adults, child_ages=child_ages or [])
        query = urlencode(params, doseq=True)
        return await self._call("get_availability", product_id, query)

    async def get_hotel(self, hotel_id: str) -> dict[str, Any]:
        return await self._call("get_hotel", hotel_id)

    async def get_procedure(self, call_type: str) -> dict[str, Any]:
        return await self._call("get_procedure", call_type)
