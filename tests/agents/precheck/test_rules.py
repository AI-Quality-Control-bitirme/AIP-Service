import pytest
from pydantic import ValidationError

from app.agents.precheck.rules import CALL_TYPES, AgentRules


def _mapping(**override):
    mapping = {ct: ["communication"] for ct in CALL_TYPES}
    mapping.update(override)
    return {"rules_version": "v1", "agents_by_call_type": mapping}


def test_null_call_type_selects_none():
    assert AgentRules.model_validate(_mapping()).select_agents(None) == ()


def test_unknown_agent_key_rejected():
    with pytest.raises(ValidationError):
        AgentRules.model_validate(_mapping(booking=["communication", "magic"]))


def test_missing_call_type_rejected():
    data = _mapping()
    del data["agents_by_call_type"]["complaint"]
    with pytest.raises(ValidationError):
        AgentRules.model_validate(data)


def test_unknown_call_type_rejected():
    with pytest.raises(ValidationError):
        AgentRules.model_validate(_mapping(refund=["communication"]))


def test_duplicate_agent_in_one_call_type_rejected():
    with pytest.raises(ValueError, match="duplicate agent keys for booking"):
        AgentRules.model_validate(_mapping(booking=["sales", "sales"]))
