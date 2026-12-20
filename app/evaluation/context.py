"""Resolve the company profile used by precheck and specialist runners.

Neither runner may point at a single hotel. Call these with the company_id from
the Admin job or call metadata. Unknown companies raise UnknownCompanyError.
Profiles come from start-up (`install_companies`), not a per-call disk read.
"""

from app.agents.precheck import Precheck, build_precheck
from app.config import Settings
from app.companies.profile import CompanyProfile, get_company
from app.llm.client import LLMClient


def precheck_context(company_id: str) -> CompanyProfile:
    """Profile for the precheck, from the in-memory start-up map.

    The composition root should pass `profile.rules` into
    `build_precheck(llm, settings, rules=profile.rules)`. `app.agents` must not
    import `app.companies` or `app.evaluation`.

    TODO(SCRUM-76 follow-up): kapadokya-konak has no Mock Hotel API / fixture
    catalog. Until it has its own data, precheck would fetch Ege Mavi products.
    Either give companies without a catalog an empty data source, or drop
    `product_knowledge` from Kapadokya's rules.
    """
    return get_company(company_id)


def build_company_precheck(llm: LLMClient, settings: Settings, company_id: str) -> Precheck:
    """Precheck runner for this company: fixture catalog plus that profile's rules."""
    return build_precheck(llm, settings, rules=precheck_context(company_id).rules)


def resolve_company_call(company_id: str, call_type: str) -> CompanyProfile:
    """Profile whose agents_for(call_type) is the specialist roster for this call."""
    profile = get_company(company_id)
    profile.agents_for(call_type)
    return profile
