# Mock Hotel API

A read-only REST API with the data of a fictional hotel company, "Ege Mavi Otel" (SoW §6.2 E4, UC06, UC07). The AI Evaluation Service checks what the representative said against it. It is not connected to a real hotel and never creates or changes bookings (SoW §6.3).

It lives in the AIP-Service repository but is a separate application: its own dependencies, tests, container and `/health`. It shares no code with `app/`, so the folder can move to its own repository unchanged (AC12).

## Requirements

- Python 3.12
- No external services.

## Setup and run

Run all commands from this folder (`mock_hotel_api/`).

Windows (PowerShell):

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python -m hotel_api
```

Linux / macOS:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m hotel_api
```

- `GET http://127.0.0.1:8003/health` → `200 {"status": "ok", "service": "mock-hotel-api", "version": "0.1.0", "data_version": "v1"}`
- Interactive API docs: `http://127.0.0.1:8003/docs`

## Container

```bash
docker build -t mock-hotel-api mock_hotel_api      # from the repository root
docker run --rm -p 8003:8003 mock-hotel-api
```

The image runs as a non-root user and has a `HEALTHCHECK` on `/health`.

## Endpoints (v1)

The contract is committed in [`openapi/v1.json`](openapi/v1.json). There are only `GET` endpoints.

| Operation | Request | Returns |
|---|---|---|
| `list_products` | `GET /v1/products` | `{"data_version": "v1", "products": [...]}`: every product with `product_id`, `name`, `room_type`, `room_name`, `rate_plan` and `rate_plan_name`, in seed order. The precheck uses it to map what was discussed to product IDs (SCRUM-90). An empty catalog returns an empty list. |
| `get_product` | `GET /v1/products/{product_id}` | Room type, rate plan, weekday / weekend price per night (rate plan discount applied), breakfast, cancellation and modification terms. |
| `get_availability` | `GET /v1/products/{product_id}/availability?arrival_date=YYYY-MM-DD&departure_date=YYYY-MM-DD` | One entry per night from arrival (inclusive) to departure (exclusive): weekday, weekend flag, price, availability; plus the total for one room. Friday and Saturday nights use the weekend price; sold-out nights have `available: false`. |
| `get_procedure` | `GET /v1/procedures/{call_type}` | Mandatory steps for `enquiry`, `booking`, `date_change`, `cancellation` or `complaint`. |

`get_product`, `get_availability` and `get_procedure` are the three SoW operations. `list_products` is the list endpoint the precheck needs (SCRUM-77 open question #2). The response fields are the same as `FixtureHotelData` in `app/tools/hotel_data.py` (SCRUM-76) plus `data_version`, so the precheck's fixture can be replaced by an HTTP client without changing its callers; see [`docs/mock-hotel-api-for-precheck.md`](../docs/mock-hotel-api-for-precheck.md).

**Data version.** Every response, including errors and `/health`, contains `data_version` (now `v1`), so an evaluation can be traced to the data it was checked against.

**Errors.** The body is `{"detail": ..., "data_version": "v1"}`.

- `404`: unknown product ID or call type, e.g. `"Unknown product_id: FAM-NRF"`.
- `422`: invalid input. A date that is not `YYYY-MM-DD` or a missing date returns the list of validation errors; `departure_date` not after `arrival_date`, or a stay longer than 30 nights, returns a message.

## Seed data

`hotel_api/data/catalog.json` is the SCRUM-28 test catalog, unchanged, with `"data_version": "v1"` added. The product IDs `STD-FLEX`, `STD-NRF`, `DLX-FLEX`, `DLX-NRF` and `FAM-FLEX` are a contract: the SCRUM-28 transcripts and the precheck are written against them. Later versions only add products, fields and dates, and change `data_version`.

Known gaps of `v1`: sold-out nights exist only on 21–22 Nov 2026, there is no `FAM-NRF`, no plan with breakfast included and no campaigns.

If the seed file is missing or malformed, the service stops at start-up with a `CatalogError`; it never serves an empty catalog.

## Configuration

| Variable | Default | Description |
|---|---|---|
| `HOST` | `127.0.0.1` | Address to listen on. The container sets `0.0.0.0`. |
| `PORT` | `8003` | Port to listen on (1–65535). |
| `LOG_LEVEL` | `info` | `critical`, `error`, `warning`, `info` or `debug`. |
| `CATALOG_PATH` | `hotel_api/data/catalog.json` | Seed file to serve. |

## Test

```bash
pytest
```

The tests cover every endpoint and its errors, that the listed product IDs are exactly the frozen five, the data version in every response, that there are no write endpoints, and that `openapi/v1.json` matches the code. After changing an endpoint or a response model, regenerate the contract and commit it:

```bash
python -m hotel_api.export_openapi
```

CI (`.github/workflows/mock-hotel-api.yml`) runs the tests, builds the image and checks `/health` in the running container.

## Project layout

```
hotel_api/
  __init__.py        service version
  __main__.py        `python -m hotel_api` entry point
  config.py          settings from environment variables
  catalog.py         seed loading and the read-only lookups
  schemas.py         response models (the OpenAPI contract)
  main.py            FastAPI application factory and error format
  export_openapi.py  writes openapi/v1.json
  api/health.py      GET /health
  api/v1.py          GET /v1/... endpoints
  data/catalog.json  seed data (v1)
openapi/v1.json      committed contract
tests/               pytest tests
```
