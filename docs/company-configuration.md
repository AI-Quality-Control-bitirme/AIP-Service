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
| `call_type` | Which agent list inside that profile to require. Required. |
| `agent_results` | One validated specialist result per selected agent. |

There is no default company. A missing `company_id` is `422`. An unknown `company_id` is `404` with `unknown company_id`. A company directory without `agent_rules.json` is `422` with `missing rules file`. An unknown `call_type` is `422`. The service never substitutes another company's files.

Precheck (SCRUM-76) calls `precheck_context(company_id)` in `app/evaluation/context.py` and uses that profile. It must not open `app/agents/rubric.json` as if it belonged to the call. Specialist runners call `resolve_company_call(company_id, call_type)` and then `load_agent(agent, llm, rubric=profile.rubric)` only for agents in `profile.agents_for(call_type)`.

## On-disk layout

```
config/companies/<company_id>/agent_rules.json
config/companies/<company_id>/rubric/rubric.json
```

`agent_rules.json` matches the call-type roster shape used by the sample profiles:

```json
{
  "company_id": "ege-mavi",
  "company_name": "Ege Mavi Otel",
  "rules_version": "ege-mavi-rules-1",
  "rubric": "rubric/rubric.json",
  "call_types": {
    "reservation": ["communication", "product", "procedure", "sales", "resolution"],
    "cancellation": ["communication", "procedure", "resolution"]
  }
}
```

`rubric` is a path relative to the company directory. It must not escape that directory. The rubric file is the same schema as `app/agents/rubric.json` (`rubric_version`, `scale`, `agents`, `scoring`). `rubric_version` is what specialist results and the aggregate response record. Changing a company's criteria or weights means bumping that version.

Every agent named in `call_types` must exist in that company's rubric. The rubric may contain extra agents; those are not required for a call that did not select them.

## Sample companies

| `company_id` | Name | Reservation agents | Cancellation agents | Rubric version |
|---|---|---|---|---|
| `ege-mavi` | Ege Mavi Otel | communication, product, procedure, sales, resolution | communication, procedure, resolution | `ege-mavi-1` |
| `kapadokya-konak` | Kapadokya Konak | communication, product, resolution | communication, resolution | `kapadokya-1` |

Kapadokya's communication criteria emphasize naming the konak and explaining the cave room, and they drop the closing criterion. Its rubric still defines a sales agent, but no call type selects it.

## Aggregate

`POST /evaluations/{call_id}/aggregate` requires a result for each agent selected for that `company_id` and `call_type`, and no others. It does not require every agent in the rubric. A cancellation at Ege Mavi can be scored without a sales result even though sales is in `ege-mavi-1`. Coverage and the weighted score use only the selected agents' criteria. The response `rubric_version` is the company rubric's version. Results stamped with a different version are rejected with `422`.
