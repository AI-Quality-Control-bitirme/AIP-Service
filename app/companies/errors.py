"""Company settings errors. Messages never hold prompts, transcript text or the token."""


class CompanyConfigError(Exception):
    """The company's settings cannot be used for this call."""


class UnknownCompanyError(CompanyConfigError):
    """Admin does not know this company_id. There is no default company."""


class SettingsUnavailableError(Exception):
    """Admin gave no settings. The same evaluation may work later."""
