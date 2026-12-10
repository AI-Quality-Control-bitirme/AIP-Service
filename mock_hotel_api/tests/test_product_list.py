import json

from fastapi.testclient import TestClient

from hotel_api.catalog import CATALOG_FILE, Catalog
from hotel_api.main import create_app

# Frozen contract: the SCRUM-28 transcripts, answer key and the precheck (SCRUM-76) use these IDs.
FROZEN_PRODUCT_IDS = ["STD-FLEX", "STD-NRF", "DLX-FLEX", "DLX-NRF", "FAM-FLEX"]


def test_list_products_returns_the_seed_catalog(client):
    response = client.get("/v1/products")

    assert response.status_code == 200
    body = response.json()
    assert body["data_version"] == "v1"
    assert [p["product_id"] for p in body["products"]] == FROZEN_PRODUCT_IDS


def test_product_ids_match_the_seed_file(client):
    seed_ids = [p["product_id"] for p in json.loads(CATALOG_FILE.read_text(encoding="utf-8"))["products"]]

    listed_ids = [p["product_id"] for p in client.get("/v1/products").json()["products"]]

    assert listed_ids == seed_ids


def test_each_item_has_the_fields_precheck_maps_with(client):
    products = client.get("/v1/products").json()["products"]

    assert products[3] == {
        "product_id": "DLX-NRF",
        "name": "Deluxe Deniz Manzaralı Oda - İadesiz Fiyat",
        "room_type": "DLX",
        "room_name": "Deluxe Deniz Manzaralı Oda",
        "rate_plan": "NRF",
        "rate_plan_name": "İadesiz Fiyat",
    }


def test_every_listed_id_works_with_get_product(client):
    for product in client.get("/v1/products").json()["products"]:
        response = client.get(f"/v1/products/{product['product_id']}")
        assert response.status_code == 200
        assert response.json()["room_name"] == product["room_name"]
        assert response.json()["rate_plan_name"] == product["rate_plan_name"]


def test_catalog_without_products_returns_an_empty_list():
    data = json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
    data["products"] = []
    client = TestClient(create_app(Catalog(data)))

    response = client.get("/v1/products")

    assert response.status_code == 200
    assert response.json() == {"data_version": "v1", "products": []}
