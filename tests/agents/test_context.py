"""AgentContext (SCRUM-84): the narrow view of a precheck result that specialist agents see."""

import pytest
from pydantic import ValidationError

from app.agents.context import AgentContext
from app.agents.precheck import PrecheckResult


def test_model_has_exactly_five_fields():
    assert set(AgentContext.model_fields) == {"call_type", "products", "stay", "company_data", "extra_lookups"}


def test_from_precheck_copies_the_five_fields(context):
    result = PrecheckResult.model_construct(
        call_type=context.call_type, products=context.products, stay=context.stay,
        company_data=context.company_data, extra_lookups=context.extra_lookups,
        raw_text="SECRET RAW", flags=("x",), tool_calls=(),
    )

    built = AgentContext.from_precheck(result)

    assert built == context
    assert "SECRET RAW" not in built.model_dump_json()


def test_context_is_frozen(context):
    with pytest.raises(ValidationError):
        context.call_type = "enquiry"
