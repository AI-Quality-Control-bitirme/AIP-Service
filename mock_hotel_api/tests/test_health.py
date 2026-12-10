from hotel_api import __version__


def test_health_returns_200_with_service_info(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "mock-hotel-api",
        "version": __version__,
        "data_version": "v1",
    }
