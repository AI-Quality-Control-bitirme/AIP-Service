# SCRUM-76: Precheck agent with tool calling – design

Date: 2026-12-10 · Card: SCRUM-76 · Branch: `task/SCRUM-76` (from `main`)

## Intent
The precheck (SoW UC06) runs before the specialist agents and builds the shared call context they use: call type, products mapped to catalog IDs, the company data for them, and the agents to run. The multi-agent pipeline found 26/30 placed errors in SCRUM-28 against 15/30 for a single prompt. `scrum-28-test/RESULTS.md` concludes that the precheck's prefetched shared data mattered most, because the agents made one tool call of their own in 16 runs. This is an interpretation: the experiment did not isolate prefetch from the agent split.

The project also expects controlled tool calling by the LLM ("controlled tool calls", SoW §2; UC07). This card adds that capability once, in a form that the precheck uses now and the specialist agents can reuse later. It also keeps what made SCRUM-28 work: every applicable mandatory lookup is made, and its outcome (successful, failed or skipped for missing input) is explicit.

## Goals
- Tool layer with the three SoW operations `get_product`, `get_availability`, `get_procedure`, behind a `HotelData` seam. First adapter: a local fixture that reads a versioned catalog file (from `scrum-28-test/data/catalog.json`).
- Every tool call is validated before it runs and logged with its input and output (UC07, AC06). An unknown tool or invalid arguments is rejected and logged, never executed.
- Tool message support in the LLM layer: a request can declare tools, a response can carry the tool calls the LLM asks for, and a conversation can continue with tool results. The LLM layer only carries these messages; it never runs a tool. Provider-neutral, with Gemini and Fake adapters.
- One shared tool loop (the runner) in `app/agents/`, used by the precheck now and available to the specialist agents later.
- The precheck: call type (five SoW values or null with a flag), products with catalog `product_id` (or null with a flag) and evidence segment IDs, stay dates, company data, selected agents, flags. Validated before it is returned (AC07).
- Unit tests with the Fake provider only (AC14). A real-LLM report on the 8 SCRUM-28 transcripts against `answer_key.json`.

## Non-goals
The mock hotel API and its HTTP adapter (SCRUM-77/90), a product-list tool, per-company rules or catalogs (SCRUM-89), changing `SpecialistAgent` to use the runner (first agent card that needs tools), an HTTP endpoint, job pipeline, correlation IDs or storing results, scoring, the other four agents.

## Anti-goals
- Company data reaching the agents without passing through the tool executor (no LLM-invented prices or terms in `company_data`).
- Executing a tool call whose name or arguments failed validation.
- Transcript text, prompts or the API key in logs (AC15). Arguments of *valid* tool calls and their results may be logged: after validation they hold only catalog IDs, dates and catalog data. Arguments of *rejected* calls can contain any text the LLM produced, even transcript text, so only the tool name (if allowlisted), the argument field names and an error code are logged for them.
- Paid API calls in unit tests.
- `google.genai` imported outside `app/llm/providers/gemini/` (existing import-boundary test).

## Approaches
**What the LLM does with the tools.**
- **A. Code-driven lookups (SCRUM-28).** The precheck LLM returns call type, products and dates; code then calls the tools. Proven, cheapest, but the LLM never calls a tool.
- **B. LLM tool calling plus a code guarantee (chosen).** The LLM may call tools while it works; afterwards code backfills any mandatory lookup it skipped, through the same executor. Builds the expected capability and keeps the SCRUM-28 guarantee.

**Where the tool loop lives.**
- **In `LLMClient`.** One call does the whole loop. Rejected: the loop is how an agent works, not how a provider is reached; SCRUM-59 drew that line ("59 transport, 60 meaning").
- **In each caller.** The precheck and each agent write their own loop. Rejected: duplication.
- **A shared runner in `app/agents/` (chosen).** `LLMClient` keeps making one request (with per-request retry); the runner owns rounds, tool execution and usage totals. This is the common industry shape (an agent is an LLM using tools in a loop; SDKs ship one shared runner). Gemini's automatic function calling is disabled so every call passes our executor.

Can chose B on 2026-12-09 and the runner on 2026-12-10. Checked against SCRUM-59 and SCRUM-60 decisions: no conflict (tool calling was a SCRUM-59 non-goal left to this card; the runner follows SCRUM-60's single generic agent; LiteLLM was rejected for owning our adapter design, and turning off Gemini's own loop follows the same reasoning).

## Decisions
- **Invalid tool call (Can, 2026-12-10):** not executed, logged, and returned to the LLM as an error result inside the round; the loop continues within the round limit. SCRUM-60 left "asking the LLM again after an invalid answer" out of its scope (a non-goal of that card, for final answers); tool rounds are a different case, and this card adds no repair request for an invalid final answer either.
- **Dependency direction:** `app/llm` imports neither `app/tools` nor `app/agents`; `app/tools` imports neither `app/llm` nor `app/agents`; `app/agents` (runner, precheck) imports both. Tool specs cross as plain data (name, description, JSON schema). A test checks these import rules, like the existing import-boundary test.
- **Layout:**
  - `app/tools/`: `hotel_data.py` (`HotelData` Protocol and `FixtureHotelData`), `specs.py` (one Pydantic argument model per tool), `executor.py` (`ToolExecutor`), `data/catalog.json`.
  - `app/llm/`: new types and the Gemini/Fake translation.
  - `app/agents/`: `tool_loop.py` (runner), `precheck/` (`precheck.py`, `schema.py`, `prompts/precheck.md`), `rules/agent_rules.json`.
- **Single source of truth for tool arguments:** each tool's Pydantic model produces both the JSON schema sent to the LLM and the validation of incoming arguments. Schemas stay flat and simple (SCRUM-59 rule). Dates are `YYYY-MM-DD` strings checked by the model; `get_availability` keeps `departure > arrival` and at most 30 nights.
- **`HotelData` seam (async):** `get_product(product_id)`, `get_availability(product_id, arrival, departure)`, `get_procedure(call_type)`, plus `list_products()` and `company_name()` and `catalog_version()` for the prompt.
  - All methods are `async`, as is `ToolExecutor.execute`. The fixture does no I/O after loading, but the HTTP adapter (SCRUM-77/90) will, and the rest of the service is async (`LLMClient.generate`, `LLMProvider.generate`). Sync now would force a signature change through executor, runner and precheck later.
  - `list_products()` returns `product_id` with the room and rate-plan display names. The prompt and the catalog-membership check use only this, never the fixture's file structure. It is not an LLM tool; it answers the card's open question 1 for now.
  - Unknown IDs raise a tool error, not a crash.
  - The fixture computes prices as SCRUM-28 `tools.py` does, except that weekend nights are found by weekday index, not by the locale-dependent `strftime("%A")` name.
- **Catalog and rules are living, versioned files:** copied from SCRUM-28 as `catalog_version: "v1"` and `rules_version: "v1"`; SCRUM-28 stays a frozen snapshot. Both are loaded once and injected (constructor arguments), so SCRUM-89 only adds "which company's files".
- **Executor:** `await execute(name, args, caller) -> ToolResult(ok, data | error)`.
  - Checks the name against the allowlist, validates arguments with the tool's model, runs it, and records `audit_id, evaluation_id, correlation_id, caller, tool, args, ok, result, duration_ms`.
  - One executor per precheck run, created with an `evaluation_id` (generated per run, so a re-run of the same transcript is distinguishable) and an optional `correlation_id` (filled once the endpoint card exists; SoW AC13). Every record gets its own `audit_id`.
  - Rejected calls are recorded with the redacted form from the anti-goals. Calls over the per-round cap are also passed to the executor and recorded as rejected, so every call the LLM asked for has exactly one record and one result.
  - One log line per call on logger `app.tools`, carrying both IDs; the records are also returned so they can be stored with the result.
- **LLM layer:**
  - Provider-neutral types: `ToolSpec(name, description, parameters)`, `ToolCall(id, name, args)`, `ToolResultMessage(call_id, name, response)`, and an assistant turn that keeps an opaque, provider-owned state (Gemini 3 needs its thought signatures sent back; only the adapter reads it).
  - `LLMResponse` gains `tool_calls` (empty by default), and its text may be empty when tool calls are present. Today the Gemini adapter raises `LLMPermanentError` when a response has no text (`adapter.py` `_to_output`); that check moves to "no text and no tool calls".
  - A new client method takes `system`, the message history, `tools`, `allow_tool_calls` and an optional `json_schema`. The existing `generate(system, prompt, json_schema)` keeps its signature and behaviour, so `SpecialistAgent` is untouched.
  - Retry, timeout and the one log line stay per request.
  - The Gemini adapter declares tools via `FunctionDeclaration(parameters_json_schema=...)`, sets `AutomaticFunctionCallingConfig(disable=True)`, reads `response.function_calls`, and replays the model's original `Content` (with its thought signatures) before the results. Results are built as `Part(function_response=FunctionResponse(id=..., name=..., response=...))`, because `Part.from_function_response` takes no `id` in 3.6.1. When Gemini gives no call IDs, results are sent in the order of the calls. These types exist in the installed `google-genai` 3.6.1 (checked locally).
  - The Fake provider can script tool calls.
- **Runner:** `run_tool_loop(llm, executor, *, caller, system, prompt, json_schema, max_tool_rounds=3)`.
  - Rounds 1–3 allow tool calls; when the LLM asks for tools, the runner executes them and sends the results back.
  - A response without tool calls is the final answer; no extra request is made. If the LLM still asks for tools after round 3, one more request is made with tool calls disabled. A precheck therefore makes at most 4 runner requests; with the client's per-request retry (up to 3) that is at most 16 provider attempts.
  - Our own validation of the final answer is the guarantee (AC07), whichever request produced it. The provider schema is added wherever the request allows it; whether it can be combined with tool declarations is the open risk below.
  - `max_tool_rounds=0` is valid (Can, 2026-12-10): no tools are declared and the precheck behaves like SCRUM-28's code-driven lookups through backfill alone. It is a setting, so if the report shows tools do not help the precheck, they are switched off without a code change.
  - At most 8 tool calls per round. Extra calls are not executed and get an error result.
  - Returns the final text, all tool records, the number of rounds and summed usage: tokens, summed LLM latency, retries and model, plus the runner's own wall time (which also covers tool execution and backoff).
  - The runner knows nothing about the precheck: it takes a tool set and a final schema. Backfill and agent selection stay outside it, so the first specialist agent that needs tools can use it unchanged.
- **Precheck input and output:**
  - Input: `run(transcript, call_date=None)`. `call_date` resolves years in spoken dates; the SCRUM-28 transcripts carry it, and in production it will come from the job. Without it, a date whose year is unclear stays null.
  - The LLM returns `call_type`, `call_type_evidence_segment_ids`, `products[mention, segment_ids, product_id]` and `stay{arrival_date, departure_date}`, as in SCRUM-28. The provider schema enforces shape; our validation enforces rules.
  - **One target stay per call (Can, 2026-12-10).** The stay is the dates the call ends on; for `date_change`, the new dates. When the call leaves it unclear which range applies, the dates are null, availability is `skipped` ("not assessable") and a flag is added. Other ranges the LLM looked up stay available in `extra_lookups`.
  - Per-product stays are deferred: they would enlarge the output schema and the backfill keys, and the sprint ends 13 Dec.
- **Precheck validation (same pattern as SCRUM-60):**
  - **Rejected** (`PrecheckOutputError`): not JSON, not an object, missing or wrongly typed top-level fields.
  - **Flagged**: call type outside the five values (set to null); `product_id` not in the catalog (set to null); evidence ID not in the transcript (dropped); a call type with no remaining evidence; a product with no remaining evidence is removed from `products` and its mention text and reason go into a flag (Can, 2026-12-10). The card requires at least one evidence ID per product (AC), and a product that cannot be traced to the transcript cannot be shown to have been discussed; a date not in ISO form or `departure ≤ arrival` (dates set to null).
  - Flags are strings in `flags`.
- **Backfill:** after the loop, code makes sure these exist, reusing the LLM's successful results with identical arguments:
  - `get_product` for every matched product;
  - `get_availability` for every matched product when both dates are known;
  - `get_procedure` when the call type is known.
  - Backfill calls use caller `precheck:backfill`, so the report shows how often the LLM skipped a lookup. At most one backfill attempt per mandatory lookup.
  - `company_data` is built only from executor results. Each mandatory lookup has a status: `ok` (with data; "not available" is an `ok` result with `all_nights_available=false`), `failed` (with the error and a flag) or `skipped` (missing input, for example no dates). Agents treat `failed` and `skipped` as "not assessable" (SoW §2.3). Each entry carries the `audit_id` of the record it came from (AC06).
  - **Extra lookups (Can, 2026-12-10):** successful LLM lookups whose arguments differ from the final answer (for example availability for dates the customer first asked about and then changed) go into `extra_lookups`, a list of `{tool, args, data, audit_id}`, which the agents also receive, labelled as lookups that do not match the final stay. `company_data` itself only holds lookups that match the final answer. Every call, successful or not, stays in `tool_calls`.
- **Agent selection:** from the injected rules by call type.
  - **Null call type (Can, 2026-12-10, provisional):** no agents are selected and a review flag is added. An uncertain type must not trigger agents the company rules exclude for the real type; for example, sales is excluded for cancellations, and a sales score would change the overall score. This differs from SCRUM-28, which ran all agents.
  - The decision is written as a comment at the selection code, naming this design doc, so it can be revisited (for example, as a per-company rule in SCRUM-89).
- **Result (`PrecheckResult`):**
  - call type, its evidence, products, stay, `company_data` (products, availability, procedure), `extra_lookups`, `selected_agents`, `flags` and `tool_calls` (records);
  - `catalog_version`, `rules_version`, `prompt_version` (hash, as SCRUM-60);
  - provider, model, summed tokens, rounds, `raw_text`.
- **Tests:**
  - Fake-provider unit tests for the card's cases: valid output, invalid JSON, unknown call type, unknown product ID, failed tool call. Also: unknown tool name, invalid arguments, round limit reached, per-round cap, `max_tool_rounds=0`, backfill, extra lookups, agent selection, import rules.
  - Executor and fixture tests against the catalog.
  - Gemini adapter tests with a mocked SDK.
  - Integration (marked, run only with Can's approval): one smoke test that covers a real tool call *and* the request after the tool result (the first request succeeding does not prove the continuation works), then the report on 8 transcripts.
- **Report:** a script runs the precheck on the 8 SCRUM-28 transcripts with Gemini 3.5 Flash Lite and writes to `docs/reports/`.
  - Per call: call type correct, exact product-ID set correct, and both correct in the same call (the SoW AC03 measure).
  - A rejected or failed precheck counts as wrong and stays in the denominator.
  - Also: flags, LLM vs backfill tool calls, requests and tokens.
  - The model, prompt, catalog and rules versions are recorded.
  - Before running, the script checks that all 8 expected IDs are present.
  - Expected cost: a few cents.
- **Pieces** (one branch, a review stop after each):
  1. Tool layer.
  2. LLM tool calling and runner, with the smoke test.
  3. Precheck, tests and report.

## Risks
- **Not verified:** whether Gemini accepts a JSON schema and custom tool declarations in the same request. Google's structured-output page lists "structured outputs with tools" as a preview feature for Gemini 3 and 4 series models; it does not say whether that includes custom function declarations or Gemini 3.5 Flash-Lite (read 2026-12-10). SCRUM-28 never combined them: its precheck had a schema and no tools, its agents had tools and no schema. The piece-2 smoke test settles it before the precheck is built. Fallback: the final round sends no tool declarations, only the schema. If Gemini rejects function-call history without declarations, the final round keeps the declarations with function calling mode `NONE` and parses the JSON from text.
- **Time:** the sprint ends 13 Dec and the card has 2 points. Piece 3's report may slip.
- **Cost (AC14):** each tool round is an extra request; the round limit and per-round cap bound it.

## Known debt (checked against upcoming cards)
- **SCRUM-77/90 (HTTP adapter):** only a new `HotelData` adapter and the composition root change, because the seam is async and the prompt reads only `list_products()`.
- **SCRUM-89 (per-company rules):** only "which company's files" is added, because catalog and rules are injected. Rule files are validated against the five known agent keys, not against the agents the rubric can load today (the rubric holds only `communication`).
- **First specialist agent with tools (acceptable debt):** `SpecialistAgent.evaluate` and its prompt move onto the runner and receive `company_data` and `extra_lookups`; `result.py` and `validation.py` may then reference `audit_id`s. Moving `communication` now would cost prompt, result and test changes for an agent that needs no tools.
- **Evaluation endpoint (acceptable debt):** header propagation, persistent audit storage and job idempotency belong to that card; this card only carries an optional `correlation_id`. `Transcript.call_id` is not used as a correlation or run ID.
- **One target stay per call (acceptable debt, Can, 2026-12-10):** a call where different products are discussed for different date ranges gets availability data for only one range; the others are "not assessable" (or sit in `extra_lookups`).
  - **When to pay it:** when the report or the product knowledge agent shows such cases matter, or with the first card that evaluates prices across several ranges.
  - **What changes then:** the LLM output schema (a stay per product), the backfill's lookup list and the precheck prompt.
  - **Prevented now at no cost:** each `company_data.availability` entry carries its own `product_id`, `arrival_date` and `departure_date` instead of being keyed by `product_id` alone, so agents and stored results keep the same shape when several ranges appear.
- **Second LLM provider (acceptable debt):** `config.py`, `factory.py` and a new adapter; the runner sees only provider-neutral turns.

## Left to the builder
- Class and function names; message type names; the new client method's name.
- How the Gemini adapter stores and restores its opaque turn state, as long as no SDK type escapes the adapter package.
- Wording of flags and error messages, as long as they name the field and the problem.
- Prompt wording, adapted from `scrum-28-test/prompts/precheck.md`, plus one line saying the tools may be used to check a product before mapping it.
