def test_get_procedure_returns_the_mandatory_steps(client):
    response = client.get("/v1/procedures/booking")

    assert response.status_code == 200
    body = response.json()
    assert body["data_version"] == "v1"
    assert body["call_type"] == "booking"
    assert [step["step_id"] for step in body["required_steps"]] == [
        "greet_with_hotel_and_name",
        "collect_guest_name_and_phone",
        "state_cancellation_policy",
        "read_back_summary_and_reference",
    ]


def test_every_call_type_of_the_seed_has_a_procedure(client):
    for call_type in ("enquiry", "booking", "date_change", "cancellation", "complaint"):
        response = client.get(f"/v1/procedures/{call_type}")
        assert response.status_code == 200
        assert response.json()["required_steps"]


def test_unknown_call_type_returns_404_with_message(client):
    response = client.get("/v1/procedures/upsell")

    assert response.status_code == 404
    assert response.json() == {"detail": "Unknown call_type: upsell", "data_version": "v1"}
