# Calling the Mock Hotel API from the precheck

For the SCRUM-76 owner. Today the precheck reads hotel data through `HotelData` (`app/tools/hotel_data.py`), served by `FixtureHotelData` from `app/tools/data/catalog.json`. The Mock Hotel API (`mock_hotel_api/`, SCRUM-77 and SCRUM-90) serves the same data over HTTP. Connecting the two is a separate card; this note is what that card needs.

## Mapping

| `HotelData` method | Request | Notes |
|---|---|---|
| `list_products()` | `GET /v1/products` | Build `ProductSummary(product_id, room_name, rate_plan_name)` from each item of `products`. The items also carry `name`, `room_type` and `rate_plan`. |
| `get_product(product_id)` | `GET /v1/products/{product_id}` | Same fields as `FixtureHotelData.get_product`, plus `data_version`. |
| `get_availability(product_id, arrival, departure)` | `GET /v1/products/{product_id}/availability?arrival_date=...&departure_date=...` | Same fields, plus `data_version`. The API also rejects stays over 30 nights, like `GetAvailabilityArgs`. |
| `get_procedure(call_type)` | `GET /v1/procedures/{call_type}` | Same fields, plus `data_version`. |
| `catalog_version` | `data_version` of any response | Read it once from `GET /v1/products` when the adapter starts. Both are `v1` today. |
| `company_name` | – | Not served by the API yet. Keep it in configuration, or ask for a small `GET /v1/company` endpoint. |

Drop `data_version` from each body before handing it to the tool executor, so the tool results stay identical to the fixture's and the precheck report does not change. Store it with the evaluation instead (UC08 traceability).

## Errors

All error bodies are `{"detail": ..., "data_version": "v1"}`.

- `404` (unknown product ID or call type): raise `ToolError(detail)`. The `detail` text names only the ID, e.g. `Unknown product_id: FAM-NRF`, the same message the fixture uses.
- `422` (invalid dates): should not happen, because `GetAvailabilityArgs` validates first; treat it as `ToolError` too.
- Connection errors, timeouts and `5xx`: not a `ToolError`; let them abort the run, as the `HotelData` error contract says.

## Running it

```bash
cd mock_hotel_api
pip install -r requirements-dev.txt
python -m hotel_api          # http://127.0.0.1:8003, docs at /docs
```

Or `docker build -t mock-hotel-api mock_hotel_api && docker run --rm -p 8003:8003 mock-hotel-api` from the repository root.

The product IDs `STD-FLEX`, `STD-NRF`, `DLX-FLEX`, `DLX-NRF` and `FAM-FLEX` are fixed; a test in `mock_hotel_api/tests/test_product_list.py` fails if one is renamed or removed.
