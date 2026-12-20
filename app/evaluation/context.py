"""Resolve the company profile used by precheck and specialist runners.

Neither runner may point at a single hotel. Call these with the company_id from
the Admin job or call metadata. Unknown companies raise UnknownCompanyError.
"""

from app.companies.profile import CompanyProfile, load_company


def precheck_context(company_id: str) -> CompanyProfile:
    """Profile for the precheck. build_precheck uses profile.rules, not the shared rules file."""
    return load_company(company_id)


def resolve_company_call(company_id: str, call_type: str) -> CompanyProfile:
    """Profile whose agents_for(call_type) is the specialist roster for this call."""
    profile = load_company(company_id)
    profile.agents_for(call_type)
    return profile
