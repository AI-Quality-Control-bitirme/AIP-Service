import json

import pytest

from hotel_api.catalog import CATALOG_FILE, Catalog, CatalogError, load_catalog


def seed() -> dict:
    return json.loads(CATALOG_FILE.read_text(encoding="utf-8"))


def test_missing_catalog_file_stops_start_up(tmp_path):
    with pytest.raises(CatalogError, match="not found"):
        load_catalog(tmp_path / "missing.json")


def test_invalid_json_stops_start_up(tmp_path):
    path = tmp_path / "catalog.json"
    path.write_text("{", encoding="utf-8")

    with pytest.raises(CatalogError, match="not valid JSON"):
        load_catalog(path)


def test_catalog_without_data_version_is_rejected():
    data = seed()
    del data["data_version"]

    with pytest.raises(CatalogError, match="data_version"):
        Catalog(data)


def test_product_with_unknown_room_type_is_rejected():
    data = seed()
    data["products"].append({"product_id": "SUI-FLEX", "room_type": "SUI", "rate_plan": "FLEX"})

    with pytest.raises(CatalogError, match="SUI-FLEX"):
        Catalog(data)


def test_procedure_result_is_a_copy():
    catalog = load_catalog()

    catalog.get_procedure("booking")["required_steps"].clear()

    assert catalog.get_procedure("booking")["required_steps"]
