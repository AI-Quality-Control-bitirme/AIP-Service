import pytest


def availability(client, product_id, arrival, departure):
    return client.get(
        f"/v1/products/{product_id}/availability",
        params={"arrival_date": arrival, "departure_date": departure},
    )


def test_friday_and_saturday_nights_use_the_weekend_price(client):
    # Thursday 10 Dec 2026 to Monday 14 Dec 2026.
    response = availability(client, "STD-FLEX", "2026-12-10", "2026-12-14")

    assert response.status_code == 200
    body = response.json()
    assert body["data_version"] == "v1"
    assert [(n["night_of"], n["weekday"], n["weekend"], n["price"]) for n in body["nights"]] == [
        ("2026-12-10", "Thursday", False, 2200),
        ("2026-12-11", "Friday", True, 2600),
        ("2026-12-12", "Saturday", True, 2600),
        ("2026-12-13", "Sunday", False, 2200),
    ]
    assert body["total_price_one_room"] == 9600
    assert body["all_nights_available"] is True
    assert body["currency"] == "TRY"


def test_sold_out_nights_are_marked_unavailable(client):
    body = availability(client, "DLX-NRF", "2026-11-20", "2026-11-23").json()

    assert [(n["night_of"], n["available"]) for n in body["nights"]] == [
        ("2026-11-20", True),
        ("2026-11-21", False),
        ("2026-11-22", False),
    ]
    assert body["all_nights_available"] is False
    assert body["total_price_one_room"] == 3230 + 3230 + 2720


def test_unknown_product_returns_404(client):
    response = availability(client, "XYZ", "2026-12-10", "2026-12-11")

    assert response.status_code == 404
    assert response.json()["detail"] == "Unknown product_id: XYZ"


@pytest.mark.parametrize(
    ("arrival", "departure", "message"),
    [
        ("2026-12-10", "2026-12-10", "departure_date must be after arrival_date"),
        ("2026-12-12", "2026-12-10", "departure_date must be after arrival_date"),
        ("2026-12-01", "2027-01-01", "the stay may be at most 30 nights"),
    ],
)
def test_impossible_stay_returns_422_with_message(client, arrival, departure, message):
    response = availability(client, "STD-FLEX", arrival, departure)

    assert response.status_code == 422
    assert response.json() == {"detail": message, "data_version": "v1"}


@pytest.mark.parametrize(
    "params",
    [
        {"arrival_date": "2026-13-01", "departure_date": "2026-12-14"},
        {"arrival_date": "tomorrow", "departure_date": "2026-12-14"},
        {"arrival_date": "2026-12-10"},
    ],
)
def test_invalid_or_missing_dates_return_422(client, params):
    response = client.get("/v1/products/STD-FLEX/availability", params=params)

    assert response.status_code == 422
    body = response.json()
    assert body["data_version"] == "v1"
    assert body["detail"][0]["loc"][0] == "query"
