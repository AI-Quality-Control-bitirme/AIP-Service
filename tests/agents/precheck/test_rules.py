import json

import pytest
from pydantic import ValidationError

from app.agents.precheck.rules import AGENT_KEYS, CALL_TYPES, RULES_FILE, AgentRules, load_rules


def _mapping(**override):
    mapping = {ct: ["communication"] for ct in CALL_TYPES}
    mapping.update(override)
    return {"rules_version": "v1", "agents_by_call_type": mapping}


def test_load_v1():
    rules = load_rules()
    assert rules.rules_version == "v1"
    assert "sales" not in rules.select_agents("cancellation")
    assert "sales" in rules.select_agents("booking")


def test_null_call_type_selects_none():
    assert load_rules().select_agents(None) == ()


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


def test_keys_not_checked_against_rubric():
    rubric = json.loads((RULES_FILE.parent.parent / "rubric.json").read_text(encoding="utf-8"))
    assert "product_knowledge" not in rubric["agents"]
    assert "product_knowledge" in AGENT_KEYS
    rules = AgentRules.model_validate(_mapping(booking=["product_knowledge"]))
    assert rules.select_agents("booking") == ("product_knowledge",)


def test_duplicate_agent_in_one_call_type_rejected():
    data = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    data["agents_by_call_type"]["booking"] = ["sales", "sales"]
    with pytest.raises(ValueError, match="duplicate agent keys for booking"):
        AgentRules.model_validate(data)
