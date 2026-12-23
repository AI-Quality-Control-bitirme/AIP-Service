"""Company settings for tests, in the exact shape Admin-Backend sends them (SCRUM-96)."""

import asyncio
import copy
import json
import threading
from collections.abc import Callable
from contextlib import contextmanager
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from app.agents import SpecialistAgent
from app.agents.prompts import PromptTemplate
from app.agents.rubric import Rubric
from app.companies import CompanyProfile, build_profile
from app.config import Settings
from app.llm import LLMClient
from app.main import create_app
from app.tools import load_fixture

SETTINGS_FILE = Path(__file__).parent / "fixtures" / "company_settings.json"
SERVICE_TOKEN = "test-service-token-with-32-characters"


def admin_client(overrides: dict[Callable, Callable]) -> TestClient:
    """Calls the service the way Admin-Backend does, with the shared token."""
    app = create_app(lambda: Settings(_env_file=None, service_token=SERVICE_TOKEN))
    app.dependency_overrides.update(overrides)
    return TestClient(app, headers={"X-Service-Token": SERVICE_TOKEN})


def company_settings(**changes: Any) -> dict[str, Any]:
    return {**json.loads(SETTINGS_FILE.read_text(encoding="utf-8")), **copy.deepcopy(changes)}


def with_agent(key: str, /, **changes: Any) -> dict[str, Any]:
    """The settings with one agent changed."""
    data = company_settings()
    data["agents"] = [{**a, **changes} if a["key"] == key else a for a in data["agents"]]
    return data


def profile() -> CompanyProfile:
    return build_profile(company_settings())


def load_rubric() -> Rubric:
    return profile().rubric


def load_prompt(agent: str) -> PromptTemplate:
    return profile().prompts[agent]


def load_agent(agent: str, llm: LLMClient) -> SpecialistAgent:
    return SpecialistAgent(agent, load_rubric(), load_prompt(agent), llm)


@contextmanager
def http_server(answer: Callable[[str, dict[str, str]], tuple[int, Any]]):
    """A real local HTTP server. `answer(path, headers)` returns (status, JSON body)."""
    requests: list[tuple[str, dict[str, str]]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            headers = {key.lower(): value for key, value in self.headers.items()}
            requests.append((self.path, headers))
            status, body = answer(self.path, headers)
            self.send_response(status)
            if status in (301, 302, 307):
                self.send_header("Location", body)
                body = {}
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests
    finally:
        server.shutdown()
        server.server_close()


def tool_endpoints(base_url: str) -> dict[str, str]:
    return {
        "get_product": f"{base_url}/v1/products/{{product_id}}",
        "get_availability": f"{base_url}/v1/products/{{product_id}}/availability",
        "get_hotel": f"{base_url}/v1/hotels/{{hotel_id}}",
        "get_procedure": f"{base_url}/v1/procedures/{{call_type}}",
    }


def sample_ota_api(path: str, headers: dict[str, str]) -> tuple[int, Any]:
    """The sample catalog, answered like the mock OTA API."""
    ota, url = load_fixture(), urlsplit(path)
    query = {key: values[0] for key, values in parse_qs(url.query).items()}
    match url.path.split("/")[2:]:
        case ["products"]:
            products = asyncio.run(ota.list_products())
            return 200, {"data_version": "v2", "products": [item.model_dump() for item in products]}
        case ["products", product_id]:
            return 200, asyncio.run(ota.get_product(product_id))
        case ["products", product_id, "availability"]:
            arrival, departure = (date.fromisoformat(query[key]) for key in ("arrival_date", "departure_date"))
            return 200, asyncio.run(ota.get_availability(product_id, arrival, departure))
        case ["hotels", hotel_id]:
            return 200, asyncio.run(ota.get_hotel(hotel_id))
        case ["procedures", call_type]:
            return 200, asyncio.run(ota.get_procedure(call_type))
    return 404, {}
