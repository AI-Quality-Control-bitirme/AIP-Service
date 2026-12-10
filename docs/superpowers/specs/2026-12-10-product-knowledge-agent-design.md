# SCRUM-84: Product knowledge agent – design

Date: 2026-12-10 · Card: SCRUM-84 · Branch: `task/SCRUM-84`, stacked on `task/SCRUM-76` until PR #5 is merged

## Intent
The product knowledge agent is the second of the five specialist agents (SoW §2.3, UC07). It checks whether what the representative says about prices, availability, room features and rate-plan terms matches the company's data. That cannot be judged from the transcript alone, so the agent reads the company data that the precheck (SCRUM-76) already fetched. In SCRUM-28, this prefetched data was what made the multi-agent design work (26/30 placed errors against 15/30).

Most of the agent is configuration, following the SCRUM-60 pattern (an agent is a rubric section plus a prompt file). The one structural change is a shared, optional way to hand call context to any specialist agent. The sales and procedure agents will reuse it later.

## Goals
- Rubric: add a `product_knowledge` agent with PK1 "Price and availability" and PK2 "Rate plan terms", copied from `scrum-28-test/config/criteria.json`, and bump `rubric_version`.
- Prompt file `prompts/product_knowledge.md`, adapted from `scrum-28-test/prompts/agents/product_knowledge.md`.
- A narrow `AgentContext` model built from a `PrecheckResult`, and `SpecialistAgent.evaluate(transcript, context=None)`.
- The LLM answer is validated exactly as for SCRUM-60. Malformed JSON, an out-of-range score, a missing reason or an unknown evidence segment ID is rejected or flagged.
- The result records `rubric_version`, the prompt version and the model ID, as today.
- Unit tests with the fake provider. One integration test with a real Gemini call on T01.

## Non-goals
- Tool calling by the specialist agents. The runner from SCRUM-76 exists, but SCRUM-28 agents rarely needed their own lookups. This is the "first specialist agent with tools" debt from the SCRUM-76 spec, and it stays open.
- Sales, procedure and problem resolution agents.
- Weights and scoring (SCRUM-85), per-company configuration (SCRUM-89) and the HTTP adapter (SCRUM-77/90).
- An endpoint or pipeline that runs precheck and agents together (SCRUM-86 glue).
- Recording, on the agent result, which catalog version the data came from. The precheck result already holds `catalog_version` for the same evaluation.
- A detection report over the 8 SCRUM-28 transcripts (E5 measures that).

## Anti-goals
- The agent judging a price or term from general knowledge instead of the company data.
- A score where the needed company data was missing, failed or skipped.
- Company data or transcript text in logs (AC15).
- A change to the communication agent's prompt or behaviour.
- Agents depending on the precheck's internal fields (`raw_text`, `tool_calls`, usage, flags).

## Approaches
**Where the agent gets company data (Can, 2026-12-10):**
- **A. Precheck data (chosen).** The branch stacks on SCRUM-76 and the agent receives the precheck's company data. The criteria can actually be judged. The cost is that this PR waits for PR #5.
- **B. Transcript only, on `main`.** Independent, but PK1 and PK2 would be mostly null, so the agent and its smoke test would prove little.

**How the data reaches the agent (Can, 2026-12-10):**
- **1. An optional context parameter on the shared `SpecialistAgent` (chosen).** It is one change in one place. Sales and procedure reuse it without code, which keeps the SCRUM-60 rule "a new agent is rubric plus prompt". Tests can pass a hand-made context or none.
- **2. A `ProductKnowledgeAgent` subclass.** It leaves the shared class untouched, but context is a need of every agent, so the next agents would copy the code or move it back.
- **3. Tool calling through the runner.** Closest to SCRUM-28, but the largest change, it costs more, and SCRUM-28 shows little benefit. It does not fit before 13 Dec.

The principles behind 1: separation of concerns (the precheck gathers, agents judge), dependency injection, open/closed (new agents need no code), composition over inheritance for a shared need, least knowledge (a narrow context, not the whole `PrecheckResult`) and YAGNI (no tools yet).

## Design

### `AgentContext` (`app/agents/context.py`)
A frozen pydantic model, the only shape agents see:
- `call_type: str | None`
- `products: tuple[ProductMatch, ...]`, the precheck's matches (`mention`, `product_id` or null, evidence IDs).
- `stay: Stay`
- `company_data: CompanyData`, holding the `products`, `availability` and `procedure` lookups, each with status `ok`, `failed` or `skipped`.
- `extra_lookups: tuple[Lookup, ...]`

`AgentContext.from_precheck(result: PrecheckResult) -> AgentContext` copies those five fields and nothing else. This is the single seam between the precheck and the agents. When `PrecheckResult` changes, only this function changes.

### Rendering (`app/agents/prompts.py`)
`format_context(context: AgentContext) -> str` returns a "## Company data" section, written as JSON with sorted keys, `ensure_ascii=False` and ISO dates:
- the call type, the matched products and the stay;
- every `company_data` lookup with its tool, args and status, and `data` only when the status is `ok`. A `failed` or `skipped` lookup is shown as not available, with no data;
- `extra_lookups` under their own key, labelled as lookups that do not match the final stay (SCRUM-76 spec).

`audit_id`s are left out; the agent output does not reference them yet.

### `SpecialistAgent`
- `evaluate(transcript, context: AgentContext | None = None)` and `build_prompt(transcript, context=None)`.
- Without context, the user prompt is exactly today's formatted transcript. With context, it is the company data section followed by a "## Transcript" section.
- The context goes into the **user** prompt, not the system prompt. The system prompt stays the versioned template, so `prompt_version` changes only when a prompt file changes.
- The caller decides which agents get context. The communication agent is not given one.
- `parse`, validation, `AgentResult` and logging are unchanged. The log line keeps its current fields; no context content is logged.

### Prompt `prompts/product_knowledge.md`
- Adapted from SCRUM-28 with the same scope (prices, totals, availability, room features, breakfast, cancellation and modification terms) and the same "do not evaluate other agents' areas" sentence.
- The Inputs section names the transcript and the company data section.
- The Tools section says the agent has no tools and must use only the company data given.
- A product-specific rule: if the representative states something for which the data section has no `ok` lookup (missing, failed or skipped), the agent scores that criterion null unless other stated facts can be checked. Lookups in `extra_lookups` may be used only for the dates they were made for. This sits on top of the common rule "judge prices only against the company data given to you".
- `{{CRITERIA}}` and `{{COMMON_RULES}}` placeholders, and the output section with `agent: "product_knowledge"`.

### Rubric
- PK1 and PK2 are copied verbatim (id, name, definition, failing example) under `agents.product_knowledge`, with title "Product knowledge".
- `rubric_version` moves from `draft-0.1` to `draft-0.2`.
- **PR #4 interplay (my call):** PR #4 (SCRUM-85) also moves to `draft-0.2` and requires a weight per criterion. Whichever PR merges second rebases. If that is this one, it moves to `draft-0.3` and adds `PK1: 1.0` and `PK2: 1.0`, equal weights like COM1–COM3; SCRUM-28 has no weights.

## Testing
Unit tests with the fake provider, with no network:
- The rubric loads with PK1 and PK2, and `load_agent("product_knowledge", llm)` works.
- `from_precheck` copies exactly the five fields.
- `build_prompt` with a context contains the company data section, the product IDs and the transcript. A `failed` or `skipped` lookup appears as not available and without data. Without a context, the prompt equals `format_transcript` (communication unchanged).
- The system prompt and `prompt_version` do not depend on the context.
- A valid PK answer gives two criteria with scores, reasons and evidence.
- Validation for PK covers malformed JSON (rejected), an out-of-range score, a missing reason and an unknown evidence segment ID (each flagged). This is the card's acceptance list.
- Neither the context's product data nor any transcript text appears in the log output.
- The import-direction test still passes, with no import cycle between `app.agents` and `app.agents.precheck`.

Integration test (`-m integration`, one Gemini call of a few thousand tokens):
- T01 (`tests/fixtures/transcripts/T01.json`, identical to SCRUM-28 T01) with a context built directly from `FixtureHotelData` lookups for DLX-FLEX and DLX-NRF and T01's stay. There is no precheck LLM call, which keeps the cost to one request.
- It asserts PK1 and PK2 are present, the result is schema-valid, nothing is flagged, and the provider, model and token counts are set.
- The answer key places a PK1 error in T01 (weekend price). The test does not assert the score, because LLM output varies; the report notes the score that came back.

## Settled after the builder check (my calls)
- The SCRUM-28 prompt's `{{COMPANY}}` placeholder is dropped. The wording becomes "a hotel", as in `communication.md`, because `render_system` rejects unfilled placeholders and `AgentContext` keeps its five fields.
- `tests/agents/precheck/test_rules.py::test_keys_not_checked_against_rubric` asserts that `product_knowledge` is not in the rubric. It changes to use an agent key that is still absent, such as `sales`, so it keeps testing that rule keys are not checked against the rubric.
- The `draft-0.1` assertions in `tests/agents/test_agent.py` and `tests/agents/test_rubric.py` move to `draft-0.2`.
- T01's stay for the integration context is 2026-11-14 to 2026-11-16 (call date 2026-11-03). The per-night weekday and weekend prices from `get_availability` make the placed PK1 error checkable.

## Change after the Codex review (2026-12-10)
The null rule for missing data was left to the prompt. Codex pointed out that the code still accepted numeric PK scores without any company data. The rubric now has `requires_company_data` (true for product knowledge):
- No context: `AgentConfigError` before any LLM call; this is a caller bug.
- A context whose product and availability lookups all failed or were skipped: PK1 and PK2 are null with a fixed Turkish reason, and no LLM call is made (AC14). The result has provider and model `none` and zero tokens.
- Partial data: unchanged; the prompt rule applies, so a checkable wrong price is still caught.

## Left to the builder
- The exact JSON layout of the company data section, within the rules above.
- Whether `format_context` lives in `prompts.py` or `context.py`, as long as the import-direction test passes.
- T01's stay dates for the integration context, taken from the T01 transcript.
- Test file names and fixture layout, following the existing `tests/agents` structure.
