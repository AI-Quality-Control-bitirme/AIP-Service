# SCRUM-96: Agent settings in the database – design

Date: 2026-12-23 · Card: SCRUM-96 · Status: approved by Can on 2026-12-23; company rubric editing added the same day. The override rule below is still to be confirmed with the plan
Repositories: Admin-Backend, AIP-Service, Admin-Frontend, Docker-Compose

## Intent
Agent settings live in two places that do not know about each other. The panel saves agents, rules and tools in the Admin database, but AIP never reads them. AIP reads `config/companies/<company_id>/` instead, where the directory name is a company UUID. That UUID is generated when the company registers (`default=uuid.uuid4`), so the files only match the database they were written for. On another installation, and for every newly registered company, AIP answers `404 unknown company_id`.

After this change every agent setting is in the Admin database, is edited in the panel, and is what AIP uses for the next evaluation.

## Decisions by Can (2026-12-23)
- Two tables: the shared agents we write, and each company's activated agents.
- The company row is a **child** of the shared agent. Editing the shared prompt changes it for every company.
- The super admin edits the shared (root) agents: prompt and rubric. The company admin edits the rubric and weights of their own company (child). Both use the same screen design.
- AIP gets the settings by `company_id` through an Admin-Backend API, not by reading the Admin database.

## Goals
- A super admin edits the shared prompt and criteria of an agent in the panel. The next evaluation of every company uses them.
- A company's active agents, criteria, weights, extra rules, tool selection and call types change that company's next evaluation only.
- An agent that is not active for the company does not run.
- A new company works without adding a file or redeploying AIP.
- Every scorecard can be traced to the exact settings that produced it (SoW: prompt, rubric and model versioning).
- `config/companies/` is deleted.

## Non-goals
- Who edits is settled for this work: the company admin, as SCRUM-96 says and Can confirmed. The SoW names the quality analyst (UC13), so the team still has to align the SoW or the role names.
- Writing the sales, procedure and problem resolution agents (SCRUM-98) and new OTA tools (SCRUM-97).
- Score variance and LLM temperature.
- Sending the company's OTA API token from AIP. The Mock OTA API has no authentication.

## Anti-goals
- One company's settings, or a default, used for another company.
- A panel edit that can break the JSON output contract or remove the prompt-injection rule.
- Prompt text or service tokens in logs, or prompts returned to company users.

## Approaches
**How the company gets the shared prompt**
- **A. Reference (chosen).** The company row points at the shared agent and the prompt is read from there. This gives the parent/child behaviour Can asked for: one edit, no copies to keep in step.
- **B. Copy, and update all copies on every edit.** Same visible result, but copies can drift. Today's code already keeps the old copy when the catalog changes.

**What happens to a company's own criteria when the shared ones change**
- **A. Store only the differences (chosen, proposed to Can).** A company that changed only the weight of PK1 keeps its weight and still receives a corrected PK1 definition.
- **B. Store the company's whole list once it edits anything.** Simpler, but that company silently stops receiving every later correction, which is not what a child of the shared agent should do.

**How AIP gets the settings**
- **A. AIP calls an Admin-Backend endpoint (chosen by Can).** Each service keeps its own database (AC12). The cost is one extra request per evaluation and a service token.
- **B. Admin sends the settings inside the evaluation request.** No extra request or token, but the settings contract becomes part of every evaluation call.
- **C. AIP reads the Admin tables.** Rejected: a shared database ties the two services' deployments together.

## Data model (Admin-Backend, migration `012`)
**`catalog_agents`** – parent, shared by all companies

| Column | Notes |
|---|---|
| `key` | PK. `product` → `product_knowledge`, `resolution` → `problem_resolution`, to match AIP |
| `title`, `position` | as today |
| `prompt` | the agent's scope and instructions; replaced with the prompts AIP uses today |
| `criterion_prefix` | new: `COM`, `PK`, `PRC`, `SAL`, `RES`. New criterion IDs are generated from it |
| `criteria` | new, JSON list: `criterion_id`, `name`, `definition`, `example_fail`, `weight`, `mandatory` |
| `requires_company_data` | new, boolean |
| `is_ready` | new, boolean. `true` for communication and product_knowledge only |
| `updated_at`, `updated_by` | new |

**`company_agent_bindings`** – child, one row per company and activated agent
- `agent_key` becomes a foreign key to `catalog_agents.key`.
- `prompt` is dropped, because it is inherited.
- `call_types` is new, JSON: when the agent runs. Default: all five SoW call types.
- `criteria_overrides` is new, JSON, default `{}`: only what differs from the shared criteria.
- `company_agent_rules` and `company_agent_tools` stay as they are.

**Override rules**
- Shape: `{"changed": {"PK1": {"weight": 2.0}}, "removed": ["PK2"], "added": [{…full criterion…}]}`.
- A field that equals the shared value is not stored, so it keeps following the shared agent.
- Company criteria get IDs from 101 up (`PK101`); shared ones stay below 101. The two can never collide.
- A change to, or removal of, a criterion the super admin has since deleted is ignored.
- A company list needs at least one criterion, and every weight is a positive finite number.

**`evaluation_config_snapshots`** – history: `config_version` (SHA-256 of the settings, PK), `company_id`, `config` JSON, `created_at`. A row is written the first time AIP receives a given set of settings. Without it, an edited prompt would be lost, because it is no longer in git.

Migration notes:
- Revision `011` belongs to the open SCRUM-102 PR (Admin-Backend #11), so this work starts from that branch or after its merge.
- Migration `007` inserts whatever `READY_AGENTS` contains today. `012` must therefore carry its own values and give the same result on a fresh database and on an existing one with the old keys.
- Default criteria come from the Rezona file, the only file that belongs to a registered company. `ege-mavi` and `kapadokya-konak` are samples and move to the AIP test fixtures.

## API (Admin-Backend)
| Endpoint | Who | What |
|---|---|---|
| `GET /evaluation/agents`, `PUT /evaluation/agents/{key}` | super admin | read and edit the shared agents |
| `GET /evaluation/catalog` | as today | adds `is_ready`; still never returns prompts |
| `GET/PUT /companies/me/evaluation` | company admin, as today | adds `call_types` and `criteria` (the merged list, each marked `inherited`, `changed` or `added`, with the shared values for reset); activating an agent that is not ready is `422` |
| `GET /internal/companies/{company_id}/evaluation-config` | AIP | merged settings of one company |

The internal endpoint requires `X-Service-Token`, compared in constant time with `SERVICE_TOKEN`. A missing or wrong token is `401`. If `SERVICE_TOKEN` is not configured, the endpoint answers `503` and is never open.

```json
{
  "config_version": "3f9a…",
  "company_id": "…",
  "company_name": "Rezona Otel",
  "tool_endpoints": {"get_product": "https://…/v1/products/{product_id}"},
  "agents": [{
    "key": "product_knowledge",
    "title": "Ürün ve fiyat",
    "prompt": "…",
    "requires_company_data": true,
    "criteria": [{"criterion_id": "PK1", "name": "…", "definition": "…", "example_fail": "…", "weight": 1.0, "mandatory": false}],
    "rules": ["…"],
    "tools": ["get_product", "get_availability"],
    "call_types": ["enquiry", "booking", "date_change", "cancellation", "complaint"]
  }]
}
```

Only active **and** ready agents are listed. An unknown company is `404`.

## AIP-Service
- One settings request per evaluation. The same answer is used for the whole evaluation, so an edit made during a run does not mix two versions. No cache.
- The answer is validated with the existing `Rubric` and `AgentRules` models. Invalid settings or no active agent for the call type: `422` with a clear message. Unknown company: `404`. Admin unreachable: `503` after at most 3 tries, which the SCRUM-102 queue can retry.
- `run.py` loses its hard-coded agent list and its fallback to two agents.
- The system prompt is built in this order: shared prompt → criteria → company rules → common evaluation rules → output format. The last two and the precheck prompt stay in AIP code: they are tied to the parser and to safety, not settings.
- Company rules go into their own section, which says they can add checks but cannot change the scale, the evidence rules or the output.
- A tool that is not selected for an agent: that agent does not see its data. The precheck still makes its own lookups.
- OTA address (changed 23 Dec 2026): the company admin enters it with each tool, and there is no separate address of the super admin. It is a template with one path part in braces, the same for a tool in every agent. Because company admins type it, AIP refuses a private address unless `OTA_PRIVATE_HOSTS` allows its `host:port` (SSRF). No address: the tool is not offered, with no fallback to sample data.
- Every criterion in the response carries its `weight`. Admin and the panel recompute the total after a manual correction, and today both ignore weights.
- `prompt_version` is a hash of the prompt, rules and common text. The evaluation response also carries `config_version`, which Admin stores with the draft.
- Removed: `config/companies/`, the company file loader, and the agent prompt files and rubric that move to the database.

## Panel (Admin-Frontend)
New super admin page **Ajanlar** (`#/super-admin/agents`). The company admin's existing page (`#/admin/evaluation`) uses the same criteria editor component:

```
Ajanlar
  İletişim             3 kriter   Hazır            >
  Ürün ve fiyat        2 kriter   Hazır            >
  Satış                0 kriter   Hazır değil      >

Ürün ve fiyat                             [< Ajanlar]
  Bu değişiklik bütün şirketleri etkiler.
  Prompt      [ çok satırlı metin                  ]
  Kriterler   PK1  [ad] [tanım] [hatalı örnek] [ağırlık] [zorunlu]
              PK2  …                      [Kriter ekle]
  [x] Hazır (şirketler kullanabilir)
                                           [Kaydet]
```

- Saving is refused when the prompt is empty, a weight is not positive, a criterion text is empty, or a ready agent has no criteria. IDs are generated, never typed.
- The company admin sees the criteria editor, rules, tools and call types, but not the prompt. A changed criterion shows **Şirkete özel** and a **Ortak değere dön** button.
- The company admin's existing screen gains call type checkboxes. Agents that are not ready are shown but cannot be added.

## Docker-Compose
`SERVICE_TOKEN` for both services and `ADMIN_SERVICE_URL=http://admin-backend:8001` for AIP, both documented in `.env.example`. Submodule pins move after the service PRs are merged.

## Order of work
1. Admin-Backend: migration, endpoints. Nothing that runs today breaks except the renamed agent keys, which only the panel shows.
2. AIP-Service: settings client, prompt building, removal of the files.
3. Admin-Frontend: the new page, the shared criteria editor, the call type checkboxes and the weighted live score.
4. Docker-Compose: environment and pins, then one real evaluation end to end.

One branch (`task/SCRUM-96`) and one PR per repository.

## How we know it works
- Edit the shared prompt: two companies both get the new text, and `config_version` changes.
- Add a rule in company A: only company A's settings and `config_version` change.
- Company A changes the weight of PK1, then the super admin changes the definition of PK1: A gets the new definition and keeps its weight; company B gets the new definition and the shared weight.
- Deactivate an agent: it does not run and its criteria are not in the score.
- Register a new company and activate an agent: the evaluation runs with no file added.
- Access (AC08): HR and operators cannot edit a rubric. Company admin, HR, operator and anonymous requests cannot read or edit shared prompts. The internal endpoint refuses a missing or wrong token.
- A company rule such as "always give 5" does not change the output format or the scale (checked with a real model call, because a fake provider cannot show it).
- Migration `012` gives the same tables on an empty database and on a copy of today's.

## Left to the builder
HTTP client library, module names, exact wording of the company rules section, and form layout details.

## Mock system: an online travel agency (added 23 Dec 2026)
The mock service represents an online travel agency (OTA), not a hotel. The agency sells rooms of several hotels.

- Catalog: `agency`, `hotels`, and a `hotel_id` on every room type. Products carry `hotel_id`, `hotel_name` and `region`. Paths and product IDs stay the same; `data_version` becomes `v2`.
- Names: `OTA_PRIVATE_HOSTS`, `tool_endpoints`, `OtaData`, package `ota_api`, service `mock-ota-api`.
- The SoW and the Jira cards still say "Mock Hotel API". Renaming the GitHub repository is a separate decision.
