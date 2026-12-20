# Company-scoped evaluation configuration

Each hotel company has its own specialist roster and rubric. Evaluation does not assume one global rubric or one agent list. This sprint is file-based: there is no Panel screen for editing these files.

## Admin → AIP contract

Admin (or the call metadata on the job) sends `company_id`. That value is the directory name under `config/companies/`. It is not the hotel's display name.

The aggregate request is `POST /evaluations/{call_id}/aggregate`:

```json
{
  "company_id": "ege-mavi",
  "call_type": "cancellation",
  "agent_results": []
}
```

| Field | Meaning |
|---|---|
| `company_id` | Which company profile to load. Required. |
| `call_type` | Which agent list inside that profile to require. Required. SoW / precheck values: `enquiry`, `booking`, `date_change`, `cancellation`, `complaint`. |
| `agent_results` | One validated specialist result per selected agent. |

There is no default company. A missing `company_id` is `422`. An unknown `company_id` is `404` with `unknown company_id`. A company directory without `agent_rules.json` is `422` with `missing rules file`. An unknown `call_type` (including the old name `reservation`) is `422`. The service never substitutes another company's files.

All company profiles are loaded and validated when the application starts. An invalid rules file or rubric fails boot, the same way an invalid `app/agents/rubric.json` does. Requests reuse those in-memory profiles.

Specialist runners call `resolve_company_call(company_id, call_type)` and then `load_agent(agent, llm, rubric=profile.rubric)` only for agents in `profile.agents_for(call_type)`.

TODO(SCRUM-76): the composition root should call `precheck_context(company_id)` and pass `profile.rules` into `build_precheck`. `app.agents` must not import `app.companies` or `app.evaluation`. Do not open a global `app/agents/rules/agent_rules.json` as if it belonged to the call.

TODO(SCRUM-76): `kapadokya-konak` has no Mock Hotel API / fixture catalog. Until it has its own hotel data, precheck would fetch Ege Mavi products and product knowledge would be scored against another hotel. Either give companies without a catalog an empty data source, or drop `product_knowledge` from Kapadokya's rules.

## On-disk layout

```
config/companies/<company_id>/agent_rules.json
config/companies/<company_id>/rubric/rubric.json
```

`agent_rules.json` uses the same shape that SCRUM-76's `app/agents/rules/agent_rules.json` will use (`rules_version`, `call_types`, `agents_by_call_type`) plus company identity and a rubric path. When that file lands, company files compose with it: one shape decides which agents run.

```json
{
  "company_id": "ege-mavi",
  "company_name": "Ege Mavi Otel",
  "rules_version": "ege-mavi-rules-1",
  "rubric": "rubric/rubric.json",
  "call_types": ["enquiry", "booking", "date_change", "cancellation", "complaint"],
  "agents_by_call_type": {
    "enquiry": ["communication", "product_knowledge", "sales", "procedure", "problem_resolution"],
    "booking": ["communication", "product_knowledge", "sales", "procedure", "problem_resolution"],
    "date_change": ["communication", "product_knowledge", "procedure", "problem_resolution"],
    "cancellation": ["communication", "product_knowledge", "procedure", "problem_resolution"],
    "complaint": ["communication", "product_knowledge", "procedure", "problem_resolution"]
  }
}
```

`rubric` is a path relative to the company directory. It must not escape that directory. The rubric file is the same schema as `app/agents/rubric.json` (`rubric_version`, `scale`, `agents`, `scoring`). `rubric_version` is what specialist results and the aggregate response record. Changing a company's criteria or weights means bumping that version.

Agent keys match the real agents: `product_knowledge` (criteria `PK1`, `PK2`) and `problem_resolution`. `sales` and `procedure` stay as placeholders until those agents exist. Every agent named in `agents_by_call_type` must exist in that company's rubric. The rubric may contain extra agents; those are not required for a call that did not select them.

## Sample companies

| `company_id` | Name | Booking agents | Cancellation agents | Rubric version |
|---|---|---|---|---|
| `ege-mavi` | Ege Mavi Otel | communication, product_knowledge, sales, procedure, problem_resolution | communication, product_knowledge, procedure, problem_resolution | `ege-mavi-1` |
| `kapadokya-konak` | Kapadokya Konak | communication, product_knowledge, problem_resolution | communication, problem_resolution | `kapadokya-1` |

Kapadokya's communication criteria emphasize naming the konak and explaining the cave room, and they drop the closing criterion. Its rubric still defines a sales agent, but no call type selects it.

`kapadokya-konak` is a config sample only. The Mock Hotel API and the fixture catalog (SCRUM-76) describe one company, Ege Mavi Otel. There is no Kapadokya hotel data to fetch.

## Aggregate

`POST /evaluations/{call_id}/aggregate` requires a result for each agent selected for that `company_id` and `call_type`, and no others. It does not require every agent in the rubric. A cancellation at Ege Mavi can be scored without a sales result even though sales is in `ege-mavi-1`. Coverage and the weighted score use only the selected agents' criteria. The response `rubric_version` is the company rubric's version. Results stamped with a different version are rejected with `422`.
