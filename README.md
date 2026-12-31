# AI Evaluation Service (AIP-Service)

The AI Evaluation Service (Epic E2 in the Statement of Work) evaluates recorded Turkish customer service calls after the transcript is ready. It contains the precheck agent, the tool execution layer for the company catalog API, the specialist agents, a final check agent, JSON schema validation and scoring. The agents are modules inside this service, not separate services.

Admin-Backend starts an evaluation with `POST /evaluations/{call_id}`. The answer is a draft; nothing is stored here. `failed_agents` names the agents that gave no result; the score is computed without them. `coverage` is the share of the criterion weights that was assessed, and `review_reasons` says why a person must check the draft (`review_required`): the codes are in [app/evaluation/review.py](app/evaluation/review.py) and [app/evaluation/run.py](app/evaluation/run.py).

If the precheck finds no call type, no specialist agent runs and the draft has no score. This is not an error. Admin-Backend can then send the type a person selected as `call_type`; the answer keeps what the AI found in `detected_call_type`.

While an evaluation runs, `GET /evaluations/{call_id}/progress` says whether it waits for the rate limit of the LLM provider.

## Requirements

- Python 3.12
- No external services are needed to run the tests or the service. A Gemini API key is needed only for `LLM_PROVIDER=gemini` and the integration test.

## Setup

Windows (PowerShell):

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

Linux / macOS:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
```

`.env` is git-ignored. Never commit secrets; add new variables to `.env.example` with a safe default or an empty value.

## Run

```bash
python -m app
```

The service reads `HOST`, `PORT` and `LOG_LEVEL` from the environment or `.env`. For development with auto-reload:

```bash
uvicorn app.main:app --reload
```

Then:

- `GET http://127.0.0.1:8000/health` → `200 {"status": "ok", "service": "ai-evaluation", "version": "0.1.0"}`
- Interactive API docs: `http://127.0.0.1:8000/docs`

## Test

```bash
pytest
```

The default run makes no paid API calls. The integration tests check the Gemini adapter against the real API (a successful JSON call, a rejected key and a network timeout; a few dozen tokens in total), check tool calling (two tests of two or three short calls each), and run the communication and product knowledge agents once each on a synthetic sample transcript (a few thousand tokens per agent; the product knowledge test builds its company data from the sample OTA catalog, so it makes no precheck call). They run only when selected; the tests that need a real key are skipped when `GEMINI_API_KEY` is not set in the environment or `.env`:

```bash
pytest -m integration
```

## Configuration

| Variable | Default | Description |
|---|---|---|
| `HOST` | `127.0.0.1` | Address to listen on. Use `0.0.0.0` inside a container. |
| `PORT` | `8000` | Port to listen on (1–65535). |
| `LOG_LEVEL` | `info` | `critical`, `error`, `warning`, `info` or `debug`. |
| `LLM_PROVIDER` | `fake` | `fake` or `gemini`. `fake` needs no key and never calls a paid API, so a fresh checkout and CI cannot spend money by accident. With `fake`, `POST /evaluations/{call_id}` answers 503; `/health`, the API docs and the aggregate endpoint work. An evaluation needs `gemini`, `GEMINI_API_KEY`, `ADMIN_SERVICE_URL` and `SERVICE_TOKEN`. |
| `GEMINI_API_KEY` | – | Secret. Required when `LLM_PROVIDER=gemini`; keep it only in `.env`. |
| `LLM_MODEL` | `gemini-3.5-flash-lite` | Model identifier sent to the provider. |
| `LLM_TIMEOUT_S` | `30` | Seconds to wait for one response. |
| `LLM_MAX_RETRIES` | `3` | Retries for temporary failures (timeouts, 429, 5xx), 0–3 (AC13). |
| `LLM_RATE_LIMIT_WAIT_S` | `100` | Total seconds one evaluation may wait when the provider's rate limit is reached. The service waits as long as the provider asks. Keep it well below `AIP_TIMEOUT_SECONDS` of Admin-Backend (180). |
| `PRECHECK_MAX_TOOL_ROUNDS` | `3` | Rounds in which the precheck LLM may call company tools, 0–3. `0` = only the lookups made by code. |
| `ADMIN_SERVICE_URL` | – | Address of Admin-Backend. Needed for an evaluation. |
| `SERVICE_TOKEN` | – | Secret. The same value as in Admin-Backend. It is sent to Admin-Backend and required on every request to this service. |
| `TOOL_TIMEOUT_S` | `10` | Seconds to wait for one answer of a company's tool address. `OTA_TIMEOUT_S` is still accepted. |
| `TOOL_PRIVATE_HOSTS` | – | `host:port` values inside our own network that a company's tool address may use, separated by commas. Every other private address is refused. `OTA_PRIVATE_HOSTS` is still accepted. |

Started with `python -m app`, the service stops at start-up with a validation error when a value is invalid. Started with `uvicorn app.main:app`, it starts, and the error appears as a 500 on the first request that needs the settings.

## Access

Every request needs `X-Service-Token`, except `/health` and the API docs (SCRUM-113). A wrong or missing token gets 401, and a service without `SERVICE_TOKEN` answers 503. The check runs before the body is read, so a refused request never reaches the LLM. It is logged with its status, path and `X-Correlation-ID`, never with the token. Docker Compose does not publish the port to the host.

## LLM client

`app/llm` is the single place the service talks to an LLM. Agents build a client with `build_llm_client(get_settings())` and call `await client.generate(system=..., prompt=..., json_schema=...)`. The response carries the text plus `provider`, `model`, `input_tokens`, `output_tokens`, `latency_s` and `retries`, so callers can store the model version (UC08) and log usage (AC14). Validating the content of the text is the agent's job.

- **Errors:** temporary failures (timeouts, 429, 5xx) are retried with 1 s, 2 s, 4 s backoff; after the last one the client raises `LLMRetriesExhaustedError` naming the cause. Permanent failures (bad request, auth, empty answer) raise `LLMPermanentError` at once. All errors derive from `LLMError`.
- **Logging:** one line per call with provider, model, tokens, latency and retries. Prompt text, system text and the API key are never logged (transcripts are personal data, AC15).
- **Tests:** `app.llm.providers.fake.FakeProvider` returns preset texts or raises preset errors; use it in agent tests instead of a real provider.
- **Import rule:** only `app/llm/providers/gemini/` may import the `google-genai` SDK. `tests/llm/test_import_boundary.py` enforces this, so another provider can be added as a new adapter without changing agent code (SoW §14).

## Agents

`app/agents` holds the specialist agents (SoW §2.3, UC07). There is one generic `SpecialistAgent` class; an agent is a key, its criteria and its prompt, which come from the company's settings (see Company settings). The common rules (`app/agents/prompts/_common_rules.md`) and the output format stay in code. The five agents of the SoW are communication, product knowledge, procedure, sales and problem resolution; their prompts and criteria are in Admin-Backend (SCRUM-98):

```python
profile = await fetch_profile(get_settings(), company_id)
agent = SpecialistAgent("communication", profile.rubric, profile.prompts["communication"], build_llm_client(get_settings()))
result = await agent.evaluate(Transcript.model_validate(data))
```

- **Input:** a diarized transcript; speakers must be `representative` or `customer`, segment IDs unique.
- **Context (optional):** `AgentContext` is the narrow part of a precheck result an agent may see: call type, matched products, stay, company data and extra lookups. `AgentContext.from_precheck` is the only place that reads a `PrecheckResult`. The context is added to the user prompt as a "Company data" JSON section; lookups that failed or were skipped show their status and no data. It never goes into the system prompt, so `prompt_version` does not depend on it. An agent gets a context when it is marked `requires_company_data` or the company selected a tool for it, and it sees only the lookups of its selected tools. An agent marked `requires_company_data` (product knowledge, procedure) raises `AgentConfigError` when called without a context, and when none of the lookups it needs succeeded (product, availability or hotel for product knowledge; the steps for procedure) it returns null criteria without calling the LLM (provider and model `none`, no tokens). When only some data is missing, the prompt tells it to judge what can be checked and to score null what cannot.
- **Customer errors:** the precheck lists the customer's own mistakes (`customer_errors`: a description and evidence). Every agent gets the list and must not lower a score because of them. When only the customer's mistake would lower a criterion, the agent returns null with `customer_error_only: true`; a lower score with that flag is removed in code. The criterion then counts in neither the score nor the weights.
- **Output:** per criterion a 0–5 score or `null`, a reason and evidence segment IDs, plus `rubric_version`, `prompt_version` (agent name and a hash of the prompt, the company rules and the common text), provider, model, tokens and the raw answer. The agent does not compute an overall score.
- **Validation (AC07):** an answer with the wrong structure (not JSON, wrong agent, missing, extra or repeated criteria) raises `AgentOutputError` and produces no result. A single bad criterion (score outside 0–5 or not an integer, missing reason, missing or unknown evidence) is flagged: it loses its score and lists its `issues`; `result.flagged_criteria` names them.
- **Changing an agent:** the super admin edits its prompt and criteria in the panel. No Python is needed.
- **Adding a sixth agent:** its key must be added to `AGENT_KEYS` (`app/agents/precheck/rules.py`) and `AgentKey` (`app/companies/profile.py`), and a migration in Admin-Backend must add it to `catalog_agents`. If it needs its own logic, subclass `SpecialistAgent` and override one step: `build_system()`, `build_prompt(transcript, context=None)` or `parse(text, transcript)`.
- **Logging:** one line per evaluation with agent, provider, model and the number of flagged criteria. Transcript text, context data, reasons and raw answers are never logged; a rejected answer is logged with a reason that names only rubric criterion IDs.

## Company settings

The settings live in the Admin-Backend database (SCRUM-96), not in this repository. For each evaluation the service makes one request, `GET {ADMIN_SERVICE_URL}/internal/companies/{company_id}/evaluation-config`, with `X-Service-Token`, and uses that answer until the evaluation ends. Nothing is cached. See [docs/company-configuration.md](docs/company-configuration.md).

## UC08 aggregation stub

POST /evaluations/{call_id}/aggregate accepts JSON `{ "company_id", "call_type", "agent_results" }`. It expects one result for every agent that company's rules select for the call type, not for every agent in the rubric, and the company rubric version on every result. A cancellation that does not select sales can still be scored. A selected agent without a result is not dropped: its criteria are returned as null with the issue "no result from this agent", and the draft needs a review (SCRUM-98). Schema failures, agents the company did not select, and stale rubric versions return 422 without a partial score. An unknown `company_id` returns 404.

The endpoint uses the weights and mandatory criteria of the company's settings, limited to the selected agents. `rubric_version` is the `config_version` of those settings.

For assessed criteria, the 0–5 score is normalized to 0–1 and weighted. The overall score is 100 × Σ(weight × score / 5) / Σ(assessed weights). A criterion's contribution is 100 × weight × score / 5 / Σ(assessed weights). The response rounds the overall score and each displayed contribution independently to two decimal places, so summing the displayed contributions can differ slightly from the displayed overall score. A null score is non-assessed: it is excluded from the score numerator and denominator and returned as a coverage gap. If no criterion is assessed, `overall_score` is null.

`coverage` is the percentage of total configured rubric weight that has an assessed score: 100 × Σ(assessed weights) / Σ(all configured weights). It complements `coverage_gaps`, which identifies the specific criteria with null scores. For a scored criterion, the request must include a non-empty reason and at least one non-empty transcript evidence ID. The aggregation endpoint has no transcript input, so it cannot confirm that an evidence ID exists; the agent-side validator checks IDs against the transcript and flags unknown IDs.

review_required is true when any configured mandatory criterion is null or any result contains validation issues. Optional null criteria still appear in coverage_gaps. The response includes the coverage percentage, missing mandatory criterion names, validation flags, per-criterion contributions, the rubric version, and validated per-agent results; it omits each agent's raw_text. This endpoint returns a draft only and does not store, publish or accept evaluations. Which agents are mandatory for a call comes from the company profile; within a selected agent the mandatory criteria are the ones marked in the company's rubric.

## Health check

`GET /health` is a liveness check: it reports that the process is up and which version is running. It does not check external dependencies, so a problem in Admin-Backend or the company catalog API does not show here.

## Project layout

```
app/
  __init__.py      service version
  __main__.py      `python -m app` entry point
  config.py        settings from environment variables (pydantic-settings)
  main.py          FastAPI application factory
  api/health.py    GET /health
  api/auth.py      service token check for every request
  api/evaluations.py  POST /evaluations/{call_id} and /evaluations/{call_id}/aggregate, GET /evaluations/{call_id}/progress
  aggregation.py   UC08 validation and weighted draft scoring
  llm/             provider-neutral LLM client, errors and fake provider
  llm/providers/gemini/  Gemini adapter (the only user of google-genai)
  agents/          transcript schema, rubric, prompts, output validation, SpecialistAgent, FinalCheckAgent
  agents/precheck/ precheck agent, validation, backfill
  tools/           catalog data protocol, sample catalog, HTTP client of the company API, tool executor
  companies/       read a company's settings from Admin-Backend and check them
  evaluation/      one company-scoped evaluation
  http_json.py     GET request that returns JSON
tests/             pytest tests (fixtures/ holds a synthetic sample transcript)
```

## Not in this service

- **In Admin-Backend:** storing results, analyst edits, publishing, reports and the evaluation queue (SCRUM-102).
- **In Docker-Compose:** the Dockerfile. SCRUM-78 moves it to this repository.
- **Not done yet:** the token usage of the precheck and the final check (SCRUM-129), and a versioned OpenAPI contract.
