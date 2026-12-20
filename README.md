# AI Evaluation Service (AIP-Service)

The AI Evaluation Service (Epic E2 in the Statement of Work) evaluates recorded Turkish hotel reservation calls after the transcript is ready. It will contain the precheck agent, the tool execution layer for the mock hotel API, the five specialist agents, JSON schema validation and scoring. The agents are modules inside this service, not separate services.

This repository is currently a **walking skeleton** (Sprint 4, SCRUM-58): a FastAPI application with environment configuration and a health check, plus the LLM provider client (SCRUM-59) the agents will use. The evaluation features are added by later cards.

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

The default run makes no paid API calls. The integration tests check the Gemini adapter against the real API (a successful JSON call, a rejected key and a network timeout; a few dozen tokens in total) and run the communication and product knowledge agents once each on a synthetic sample transcript (a few thousand tokens per agent; the product knowledge test builds its company data from the fixture hotel data, so it makes no precheck call). They run only when selected; the tests that need a real key are skipped when `GEMINI_API_KEY` is not set in the environment or `.env`:

```bash
pytest -m integration
```

## Configuration

| Variable | Default | Description |
|---|---|---|
| `HOST` | `127.0.0.1` | Address to listen on. Use `0.0.0.0` inside a container. |
| `PORT` | `8000` | Port to listen on (1–65535). |
| `LOG_LEVEL` | `info` | `critical`, `error`, `warning`, `info` or `debug`. |
| `LLM_PROVIDER` | `fake` | `fake` or `gemini`. `fake` needs no key and never calls a paid API, so a fresh checkout and CI cannot spend money by accident. Deployments set `gemini`. |
| `GEMINI_API_KEY` | – | Secret. Required when `LLM_PROVIDER=gemini`; keep it only in `.env`. |
| `LLM_MODEL` | `gemini-3.5-flash-lite` | Model identifier sent to the provider. |
| `LLM_TIMEOUT_S` | `30` | Seconds to wait for one response. |
| `LLM_MAX_RETRIES` | `3` | Retries for temporary failures (timeouts, 429, 5xx), 0–3 (AC13). |

Invalid values stop the service at start-up with a validation error.

## LLM client

`app/llm` is the single place the service talks to an LLM. Agents build a client with `build_llm_client(get_settings())` and call `await client.generate(system=..., prompt=..., json_schema=...)`. The response carries the text plus `provider`, `model`, `input_tokens`, `output_tokens`, `latency_s` and `retries`, so callers can store the model version (UC08) and log usage (AC14). Validating the content of the text is the agent's job.

- **Errors:** temporary failures (timeouts, 429, 5xx) are retried with 1 s, 2 s, 4 s backoff; after the last one the client raises `LLMRetriesExhaustedError` naming the cause. Permanent failures (bad request, auth, empty answer) raise `LLMPermanentError` at once. All errors derive from `LLMError`.
- **Logging:** one line per call with provider, model, tokens, latency and retries. Prompt text, system text and the API key are never logged (transcripts are personal data, AC15).
- **Tests:** `app.llm.providers.fake.FakeProvider` returns preset texts or raises preset errors; use it in agent tests instead of a real provider.
- **Import rule:** only `app/llm/providers/gemini/` may import the `google-genai` SDK. `tests/llm/test_import_boundary.py` enforces this, so another provider can be added as a new adapter without changing agent code (SoW §14).

## Agents

`app/agents` holds the specialist agents (SoW §2.3, UC07). There is one generic `SpecialistAgent` class; an agent is a key, its criteria in `app/agents/rubric.json` and a prompt file `app/agents/prompts/<key>.md` (plus the shared `_common_rules.md`). There are two so far: communication (COM1 Greeting, COM2 Politeness and clarity, COM3 Closing) and product knowledge (PK1 Price and availability, PK2 Rate plan terms):

```python
agent = load_agent("communication", build_llm_client(get_settings()))
result = await agent.evaluate(Transcript.model_validate(data))

pk = load_agent("product_knowledge", build_llm_client(get_settings()))
result = await pk.evaluate(transcript, AgentContext.from_precheck(precheck_result))
```

- **Input:** a diarized transcript; speakers must be `representative` or `customer`, segment IDs unique.
- **Context (optional):** `AgentContext` is the narrow part of a precheck result an agent may see: call type, matched products, stay, company data and extra lookups. `AgentContext.from_precheck` is the only place that reads a `PrecheckResult`. The context is added to the user prompt as a "Company data" JSON section; lookups that failed or were skipped show their status and no data. It never goes into the system prompt, so `prompt_version` does not depend on it. The caller decides which agents get a context: product knowledge needs one, communication gets none. An agent marked `requires_company_data` in the rubric (product knowledge) raises `AgentConfigError` when called without a context, and when no product or availability lookup succeeded it returns null criteria without calling the LLM (provider and model `none`, no tokens). When only some data is missing, the prompt tells it to judge what can be checked and to score null what cannot.
- **Output:** per criterion a 0–5 score or `null`, a reason and evidence segment IDs, plus `rubric_version`, `prompt_version` (agent name and a hash of the prompt text, so it changes whenever the prompt changes), provider, model, tokens and the raw answer. The agent does not compute an overall score.
- **Validation (AC07):** an answer with the wrong structure (not JSON, wrong agent, missing, extra or repeated criteria) raises `AgentOutputError` and produces no result. A single bad criterion (score outside 0–5 or not an integer, missing reason, missing or unknown evidence) is flagged: it loses its score and lists its `issues`; `result.flagged_criteria` names them.
- **Adding an agent:** add its criteria under `agents.<key>` in `rubric.json` and write `prompts/<key>.md` with the `{{CRITERIA}}` and `{{COMMON_RULES}}` placeholders. No Python is needed unless the agent needs its own logic; then subclass `SpecialistAgent` and override one step: `build_system()`, `build_prompt(transcript, context=None)` or `parse(text, transcript)`. `evaluate` calls `build_prompt(transcript)` when there is no context, so a one-argument override still works for agents that never get one; an agent that gets a context needs the two-argument form.
- **Logging:** one line per evaluation with agent, provider, model and the number of flagged criteria. Transcript text, context data, reasons and raw answers are never logged; a rejected answer is logged with a reason that names only rubric criterion IDs.

## Company configuration

Evaluation is scoped to the hotel company. `company_id` on the Admin job selects `config/companies/<company_id>/`, which holds that company's `agent_rules.json` and rubric. The rules file uses the same shape as SCRUM-76's `app/agents/rules/agent_rules.json` (`call_types` + `agents_by_call_type`). Call types are the SoW / precheck set: `enquiry`, `booking`, `date_change`, `cancellation`, `complaint`. Two samples ship in the repo: `ege-mavi` (Ege Mavi Otel) and `kapadokya-konak` (Kapadokya Konak, config sample only — it has no hotel data in the Mock Hotel API / fixture catalog). Unknown company ids return 404. There is no fallback company. See [docs/company-configuration.md](docs/company-configuration.md).

`precheck_context(company_id)` and `resolve_company_call(company_id, call_type)` are the company-scoped entry points. They use the profiles loaded at start-up. `build_company_precheck(llm, settings, company_id)` passes `profile.rules` into `build_precheck`; `app.agents` does not import `app.companies`. The shared `app/agents/rubric.json` (and `app.state.rubric`) remains the default for agent unit tests when no company is in play; the aggregate endpoint does not use it.

## UC08 aggregation stub

POST /evaluations/{call_id}/aggregate accepts JSON `{ "company_id", "call_type", "agent_results" }`. It requires one result for every agent that company's rules select for the call type, not for every agent in the rubric, and the company rubric version on every result. A cancellation that does not select sales can still be scored. Schema failures, missing or unexpected agents, and stale rubric versions return 422 without a partial score. An unknown `company_id` returns 404.

The endpoint uses `scoring.weights` and `scoring.mandatory_criteria` from the company rubric, limited to the selected agents. At start-up the application validates `app/agents/rubric.json` and every company profile; an invalid rules file or rubric fails boot. Requests reuse those in-memory profiles. The shared agent rubric is `draft-0.3` (communication COM1–COM3 and product knowledge PK1/PK2; only COM1–COM3 are mandatory, because product knowledge is null when the call discusses no product). Company rubrics carry their own versions (`ege-mavi-1`, `kapadokya-1`) and include placeholder `sales`, `procedure` and `problem_resolution`.

For assessed criteria, the 0–5 score is normalized to 0–1 and weighted. The overall score is 100 × Σ(weight × score / 5) / Σ(assessed weights). A criterion's contribution is 100 × weight × score / 5 / Σ(assessed weights). The response rounds the overall score and each displayed contribution independently to two decimal places, so summing the displayed contributions can differ slightly from the displayed overall score. A null score is non-assessed: it is excluded from the score numerator and denominator and returned as a coverage gap. If no criterion is assessed, `overall_score` is null.

`coverage` is the percentage of total configured rubric weight that has an assessed score: 100 × Σ(assessed weights) / Σ(all configured weights). It complements `coverage_gaps`, which identifies the specific criteria with null scores. For a scored criterion, the request must include a non-empty reason and at least one non-empty transcript evidence ID. The aggregation endpoint has no transcript input, so it cannot confirm that an evidence ID exists; the agent-side validator checks IDs against the transcript and flags unknown IDs.

review_required is true when any configured mandatory criterion is null or any result contains validation issues. Optional null criteria still appear in coverage_gaps. The response includes the coverage percentage, missing mandatory criterion names, validation flags, per-criterion contributions, the rubric version, and validated per-agent results; it omits each agent's raw_text. This endpoint returns a draft only and does not store, publish or accept evaluations. Which agents are mandatory for a call comes from the company profile; within a selected agent the mandatory criterion list is the company rubric's static list.

The shared agent rubric contains the communication and product knowledge agents. Company profiles add the placeholder agents each hotel actually runs. Most aggregation tests use a test-only rubric and fixtures, so they do not depend on the production weights; those tests inject that rubric and do not read a company directory.

## Health check

`GET /health` is a liveness check: it reports that the process is up and which version is running. It does not check external dependencies, because the service has none yet.

## Project layout

```
app/
  __init__.py      service version
  __main__.py      `python -m app` entry point
  config.py        settings from environment variables (pydantic-settings)
  main.py          FastAPI application factory
  api/health.py    GET /health
  api/evaluations.py  POST /evaluations/{call_id}/aggregate
  aggregation.py   UC08 validation and weighted draft scoring
  llm/             provider-neutral LLM client, errors and fake provider
  llm/providers/gemini/  Gemini adapter (the only user of google-genai)
  agents/          transcript schema, rubric, prompts, output validation, SpecialistAgent
  agents/precheck/ precheck agent, validation, backfill
  agents/rules/    default agent_rules.json (same shape as company files)
  tools/           hotel data protocol, fixture catalog, tool executor
  companies/       load config/companies/<company_id>/ into a profile at start-up
  evaluation/      precheck and specialist entry points, both company-scoped
config/companies/  sample hotel profiles (agent_rules.json and rubric/)
tests/             pytest tests (fixtures/ holds a synthetic sample transcript)
```

## Not in this card

Final publish/accept storage, analyst edits, historical dashboards, storing usage and cost, connecting the precheck to the Mock Hotel API, the sales / procedure / problem_resolution specialist implementations, versioned OpenAPI contracts, correlation IDs, database, job queue and the container image are planned in other cards. Call-type agent selection is configured per company in `config/companies/`.
