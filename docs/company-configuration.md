# Company settings

Admin-Backend owns the settings and AIP-Service reads them through its API (SCRUM-96). There are no company files in this repository and no fallback company.

## Where a setting comes from

| Setting | Edited by | Where in the panel |
|---|---|---|
| Agent prompt, shared criteria and weights | Super admin | Ajanlar |
| The company's own criteria and weights, rules, tools and call types | Company admin | Değerlendirme |
| Address of each tool in the company's OTA API | Company admin | Değerlendirme |
| Common rules, output format, precheck prompt, final check prompt | Developers | this repository (`app/agents`) |

A company inherits the shared agent and stores only its differences, so a correction of the super admin reaches every company.

## Contract

`GET /internal/companies/{company_id}/evaluation-config` with the header `X-Service-Token`. `tests/fixtures/company_settings.json` is an example of the answer. AIP-Service checks it in `app/companies/profile.py`.

| Situation | Status of the evaluation request |
|---|---|
| Unknown company | `404` |
| Invalid settings, or no active agent for the call type | `422` |
| Admin-Backend unreachable, refuses the token, or `ADMIN_SERVICE_URL` / `SERVICE_TOKEN` not set | `503`, after at most 3 tries |

## How the settings are used

- The system prompt is: agent prompt, criteria, company rules, common rules, output format. Company text is put on one line, so it cannot open a section of its own.
- An agent sees only the lookups of the tools the company selected for it. Product knowledge without tools is not scored.
- A tool address is a template with the place of the value in braces: `https://ota.example/v1/products/{product_id}`. A tool has one address in the company. The product list is read from the part before the braces.
- The tools are `get_product`, `get_availability`, `get_hotel` and `get_procedure`. `get_hotel` (SCRUM-97) returns the facilities on record. It is called once for each hotel of the matched products; the hotel ID comes from the product list.
- `TOOL_TIMEOUT_S` limits each lookup. An unknown ID (404) or a refused input (422) is a failed lookup. A timeout, a connection error, a 5xx or a changed `data_version` stops the evaluation. There are no retries.
- Without an address for a tool, that tool is not offered. There is no fallback to sample data.
- Company admins type the addresses, so AIP-Service refuses one inside our own network unless `TOOL_PRIVATE_HOSTS` names its `host:port`. It also follows no redirects.
- The response carries `config_version`, a hash of the settings. Admin-Backend keeps the settings behind each version.
