import pytest

from app.companies import CompanyConfigError, build_profile
from tests.support import company_settings, with_agent


def test_rubric_carries_the_company_weights_and_config_version():
    data = with_agent("communication")
    data["agents"][1]["criteria"][0]["weight"] = 2.5
    data["config_version"] = "a" * 64

    profile = build_profile(data)

    assert profile.company_name == "Ege Mavi Seyahat"
    assert profile.rubric.rubric_version == "a" * 64
    assert profile.rubric.scoring.weights == {"COM1": 1.0, "COM2": 1.0, "COM3": 1.0, "PK1": 2.5, "PK2": 1.0}
    assert profile.rubric.scoring.mandatory_criteria == ("COM1", "COM2", "COM3")
    assert profile.rubric.agents["product_knowledge"].requires_company_data is True


def test_agents_run_only_for_their_call_types():
    profile = build_profile(with_agent("product_knowledge", call_types=["booking"]))

    assert profile.agents_for("booking") == ("communication", "product_knowledge")
    assert profile.agents_for("cancellation") == ("communication",)


def test_unknown_call_type_is_a_config_error():
    with pytest.raises(CompanyConfigError, match="unknown call type 'reservation'"):
        build_profile(company_settings()).agents_for("reservation")


def test_call_type_without_an_active_agent_is_a_config_error():
    data = with_agent("communication", call_types=["booking"])
    data["agents"] = data["agents"][:1]

    with pytest.raises(CompanyConfigError, match="no active agent for call type 'enquiry'"):
        build_profile(data).agents_for("enquiry")


def test_company_without_an_active_agent_is_a_config_error():
    with pytest.raises(CompanyConfigError, match="no active agent"):
        build_profile(company_settings(agents=[]))


@pytest.mark.parametrize(
    "changes",
    [
        {"key": "magic"},
        {"prompt": ""},
        {"criteria": []},
        {"call_types": ["reservation"]},
        {"tools": ["book_room"]},
        {"criteria": [{"criterion_id": "COM1", "name": "n", "definition": "d", "example_fail": "e", "weight": 0, "mandatory": False}]},
    ],
)
def test_invalid_settings_are_a_config_error_without_the_values(changes):
    with pytest.raises(CompanyConfigError, match="invalid settings") as error:
        build_profile(with_agent("communication", **changes))
    # Settings hold prompts, so the message names fields and never values.
    assert "Communication Agent" not in str(error.value)


@pytest.mark.parametrize(
    "endpoints",
    [
        {"get_product": "file:///etc/{id}"},
        {"get_product": "https://ota.example/v1/products"},
        {"get_product": "https://ota.example/{a}/{b}"},
        {"get_product": "https://{id}/v1/products"},
        {"book_room": "https://ota.example/{id}"},
    ],
)
def test_tool_addresses_are_checked(endpoints):
    with pytest.raises(CompanyConfigError, match="tool_endpoints"):
        build_profile(company_settings(tool_endpoints=endpoints))


def test_tools_are_kept_per_agent():
    tools = build_profile(company_settings()).tools
    assert tools == {"communication": (), "product_knowledge": ("get_availability", "get_product")}
