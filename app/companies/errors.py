"""Company profile errors. Messages name the company id, never transcript text."""


class CompanyConfigError(Exception):
    """The company profile exists but cannot be used."""


class UnknownCompanyError(CompanyConfigError):
    """No on-disk profile for this company_id. There is no default company."""


class MissingRulesError(CompanyConfigError):
    """The company directory exists but agent_rules.json is missing."""
