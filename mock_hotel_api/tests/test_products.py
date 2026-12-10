def test_get_product_returns_seeded_flexible_rate(client):
    response = client.get("/v1/products/STD-FLEX")

    assert response.status_code == 200
    body = response.json()
    assert body["data_version"] == "v1"
    assert body["product_id"] == "STD-FLEX"
    assert body["room_name"] == "Standart Oda"
    assert body["rate_plan_name"] == "Esnek Fiyat"
    assert body["weekday_price_per_night"] == 2200
    assert body["weekend_price_per_night"] == 2600
    assert body["weekend_nights"] == ["Friday", "Saturday"]
    assert body["currency"] == "TRY"
    assert body["breakfast_included"] is False
    assert body["breakfast_addon_per_person_per_night"] == 350
    assert body["cancellation"].startswith("Girişe 3 gün")


def test_get_product_applies_the_non_refundable_discount(client):
    body = client.get("/v1/products/DLX-NRF").json()

    assert body["weekday_price_per_night"] == 2720
    assert body["weekend_price_per_night"] == 3230
    assert body["modification"] == "Tarih değişikliği yapılamaz."


def test_unknown_product_returns_404_with_message(client):
    response = client.get("/v1/products/FAM-NRF")

    assert response.status_code == 404
    assert response.json() == {"detail": "Unknown product_id: FAM-NRF", "data_version": "v1"}
